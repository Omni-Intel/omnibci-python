//! Managed CH585F + ADS1298 EMG-8CH BLE and USB Dongle session.
mod controls;
use super::{
    BlePeer,
    frontend::{self, Settings},
    imu,
    transport::{Command, Event, Transport},
};
use crate::session_types::{Error, Result, Samples, Snapshot, State};
use controls::Controls;
use crossbeam_channel::{Receiver, Sender, bounded};
use omnibci_sdk::{
    protocol::{EegFrame, FrontendConfig, sequence_gap_size},
    transport::DeviceMetadata,
};
use std::{
    sync::{Arc, Mutex},
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

fn start_command() -> Vec<u8> {
    vec![super::ble::CMD_START]
}

fn lock_snapshot(shared: &Mutex<Snapshot>) -> std::sync::MutexGuard<'_, Snapshot> {
    match shared.lock() {
        Ok(snapshot) => snapshot,
        Err(poison) => {
            let mut snapshot = poison.into_inner();
            snapshot.state = State::Faulted;
            snapshot.error = Some(Error::WorkerPanicked);
            shared.clear_poison();
            snapshot
        }
    }
}

fn publish_snapshot(shared: &Mutex<Snapshot>, state: &mut Snapshot) {
    let mut snapshot = lock_snapshot(shared);
    if snapshot.error == Some(Error::WorkerPanicked) {
        state.state = State::Faulted;
        state.error = Some(Error::WorkerPanicked);
    }
    *snapshot = state.clone();
}

struct Request {
    action: Action,
    deadline: Instant,
    reply: Sender<Result<()>>,
}

enum Action {
    Ready,
    Start,
    Stop,
    RefreshImu,
    SetImu(bool),
    ReadMagnetic(Sender<Result<imu::MagneticSample>>),
    ConfigureFrontend(Settings),
}

struct Pending {
    request: Request,
}

pub struct Device {
    controls: Arc<Mutex<Controls>>,
    requests: Sender<Request>,
    samples: Receiver<Samples>,
    snapshot: Arc<Mutex<Snapshot>>,
    shutdown: Sender<()>,
    done: Receiver<Result<()>>,
    worker: Option<JoinHandle<()>>,
}

impl Device {
    /// Connect through the CH585 BLE driver using a discovery key.
    pub fn connect_ble(key: impl Into<String>, timeout: Duration) -> Result<Self> {
        Self::connect_with(super::spawn_ble(), Some(key.into()), false, timeout)
    }

    /// Connect through a CH585 USB Dongle receiver, optionally targeting an explicit BLE MAC.
    pub fn connect_dongle(
        port_name: impl Into<String>,
        target: Option<BlePeer>,
        timeout: Duration,
    ) -> Result<Self> {
        let transport = super::spawn_dongle_target(port_name.into(), target);
        let device = Self::connect_with(transport, None, true, Duration::ZERO)?;
        device.request(Action::Ready, timeout)?;
        Ok(device)
    }

    #[cfg(test)]
    pub(crate) fn from_transport(transport: Transport, is_dongle: bool) -> Self {
        Self::connect_with(transport, None, is_dongle, Duration::ZERO)
            .expect("a keyless session always constructs")
    }

    fn connect_with(
        transport: Transport,
        key: Option<String>,
        is_dongle: bool,
        timeout: Duration,
    ) -> Result<Self> {
        let Transport {
            command: commands,
            events,
        } = transport;
        if let Some(key) = &key {
            let _ = commands.try_send(Command::Scan);
            let _ = commands.try_send(Command::Connect(key.clone()));
        }
        let (requests, requests_rx) = bounded(32);
        let (samples_tx, samples) = bounded(128);
        let (shutdown, shutdown_rx) = bounded(1);
        let (done_tx, done) = bounded(1);
        let initial = Snapshot {
            sample_rate_hz: 1000,
            ..Snapshot::default()
        };
        let snapshot = Arc::new(Mutex::new(initial));
        let shared = snapshot.clone();
        let mut worker = Worker::new(commands, samples_tx, shared, is_dongle);
        let controls = worker.controls.clone();
        let worker = thread::spawn(move || {
            let result = worker.run(requests_rx, events, shutdown_rx);
            let _ = worker
                .commands
                .send_timeout(Command::Shutdown, Duration::from_millis(100));
            drop(worker.commands);
            worker.state.state = if worker.state.error.is_some() {
                State::Faulted
            } else {
                State::Closed
            };
            publish_snapshot(&worker.shared, &mut worker.state);
            let _ = done_tx.send(result);
        });
        let device = Self {
            controls,
            requests,
            samples,
            snapshot,
            shutdown,
            done,
            worker: Some(worker),
        };
        if key.is_some() {
            device.request(Action::Ready, timeout)?;
        }
        Ok(device)
    }

    fn request(&self, action: Action, timeout: Duration) -> Result<()> {
        if let Some(error) = self.snapshot().error {
            return Err(error);
        }
        if timeout.is_zero() {
            return Err(Error::Timeout);
        }
        let (reply, result) = bounded(1);
        let deadline = Instant::now().checked_add(timeout).ok_or(Error::Timeout)?;
        self.requests
            .try_send(Request {
                action,
                deadline,
                reply,
            })
            .map_err(|_| self.snapshot().error.unwrap_or(Error::Disconnected))?;
        result.recv_timeout(timeout).map_err(|e| {
            self.snapshot().error.unwrap_or(match e {
                crossbeam_channel::RecvTimeoutError::Timeout => Error::Timeout,
                crossbeam_channel::RecvTimeoutError::Disconnected => Error::Disconnected,
            })
        })?
    }

    pub fn snapshot(&self) -> Snapshot {
        lock_snapshot(&self.snapshot).clone()
    }

    pub fn start(&mut self, timeout: Duration) -> Result<()> {
        if self.snapshot().state != State::Ready {
            return Err(Error::InvalidState);
        }
        while self.samples.try_recv().is_ok() {}
        self.request(Action::Start, timeout)
    }

    pub fn stop(&mut self, timeout: Duration) -> Result<()> {
        if !matches!(self.snapshot().state, State::Ready | State::Streaming) {
            return Err(Error::InvalidState);
        }
        self.request(Action::Stop, timeout)
    }

    pub fn read(&self, timeout: Duration) -> Result<Samples> {
        if let Some(error) = self.snapshot().error {
            return Err(error);
        }
        self.samples.recv_timeout(timeout).map_err(|e| {
            self.snapshot().error.unwrap_or(match e {
                crossbeam_channel::RecvTimeoutError::Timeout => Error::Timeout,
                _ => Error::Disconnected,
            })
        })
    }

    pub fn close(&mut self, timeout: Duration) -> Result<()> {
        if self.worker.is_none() {
            return self.snapshot().error.map_or(Ok(()), Err);
        }
        let deadline = Instant::now().checked_add(timeout).ok_or(Error::Timeout)?;
        let stop = if matches!(
            self.snapshot().state,
            State::Starting | State::Streaming | State::Stopping
        ) {
            self.stop(timeout)
        } else {
            Ok(())
        };
        let _ = self.shutdown.try_send(());
        let exited = self
            .done
            .recv_timeout(deadline.saturating_duration_since(Instant::now()))
            .map_err(|_| Error::Timeout)?;
        if let Some(worker) = self.worker.take() {
            worker.join().map_err(|_| Error::WorkerPanicked)?;
        }
        stop.and(exited)
            .and_then(|_| self.snapshot().error.map_or(Ok(()), Err))
    }
}

impl Drop for Device {
    fn drop(&mut self) {
        let _ = self.close(Duration::from_secs(6));
    }
}

struct Worker {
    controls: Arc<Mutex<Controls>>,
    initial_frontend_received: bool,
    is_dongle: bool,
    commands: Sender<Command>,
    samples: Sender<Samples>,
    shared: Arc<Mutex<Snapshot>>,
    state: Snapshot,
    pending: Option<Pending>,
    previous: Option<u32>,
    index: u64,
    sample_rate_hz: usize,
}

impl Worker {
    fn new(
        commands: Sender<Command>,
        samples: Sender<Samples>,
        shared: Arc<Mutex<Snapshot>>,
        is_dongle: bool,
    ) -> Self {
        Self {
            controls: Arc::default(),
            initial_frontend_received: false,
            is_dongle,
            commands,
            samples,
            shared,
            state: Snapshot {
                sample_rate_hz: 1000,
                ..Snapshot::default()
            },
            pending: None,
            previous: None,
            index: 0,
            sample_rate_hz: 1000,
        }
    }

    fn send(&self, command: Command) -> Result<()> {
        self.commands
            .try_send(command)
            .map_err(|_| Error::Transport("device command queue unavailable".into()))
    }

    fn publish(&mut self) {
        publish_snapshot(&self.shared, &mut self.state);
    }

    fn complete(&mut self, result: Result<()>) {
        self.publish();
        if let Some(pending) = self.pending.take() {
            let result = if self.state.error == Some(Error::WorkerPanicked) {
                Err(Error::WorkerPanicked)
            } else {
                result
            };
            let _ = pending.request.reply.try_send(result);
        }
    }

    fn fault(&mut self, error: Error) {
        self.state.error = Some(error.clone());
        self.state.state = State::Faulted;
        self.complete(Err(error));
    }

    fn run(
        &mut self,
        requests: Receiver<Request>,
        events: Receiver<Event>,
        shutdown: Receiver<()>,
    ) -> Result<()> {
        loop {
            if self.state.state == State::Faulted {
                break;
            }
            crossbeam_channel::select_biased! {
                recv(shutdown) -> _ => break,
                recv(requests) -> request => match request {
                    Ok(request) => self.control(request),
                    Err(_) => break,
                },
                recv(events) -> event => match event {
                    Ok(event) => if let Err(error) = self.event(event) { self.fault(error); },
                    Err(_) => self.fault(Error::Disconnected),
                },
                default(Duration::from_millis(5)) => {},
            }
            if let Err(error) = self.tick() {
                self.fault(error);
            }
            self.publish();
        }
        self.clear_controls();
        self.complete(Err(Error::Disconnected));
        let _ = self
            .commands
            .send_timeout(Command::StopAndDrain, Duration::from_millis(100));
        match self.state.error.clone() {
            Some(error) => Err(error),
            None => Ok(()),
        }
    }

    fn control(&mut self, request: Request) {
        if Instant::now() >= request.deadline {
            let _ = request.reply.try_send(Err(Error::Timeout));
            return;
        }
        if self.pending.is_some() {
            let _ = request.reply.try_send(Err(Error::InvalidState));
            return;
        }
        let result = match &request.action {
            Action::ConfigureFrontend(settings) if self.state.state == State::Ready => {
                if self.initial_frontend_received {
                    self.write_frontend(settings)
                } else {
                    Ok(())
                }
            }
            Action::RefreshImu | Action::SetImu(_)
                if matches!(self.state.state, State::Ready | State::Streaming) =>
            {
                if let Err(error) = self.begin_imu_request(&request.action) {
                    let _ = request.reply.try_send(Err(error));
                    return;
                }
                Ok(())
            }
            Action::ReadMagnetic(_) if self.state.state == State::Ready => {
                if let Err(error) = self.send(Command::Write(vec![imu::GET_MAG])) {
                    let _ = request.reply.try_send(Err(error));
                    return;
                }
                Ok(())
            }
            Action::Ready if self.state.state == State::Ready => {
                let _ = request.reply.try_send(Ok(()));
                return;
            }
            Action::Ready if self.state.state == State::Connecting => Ok(()),
            Action::Start if self.state.state == State::Ready => {
                self.previous = None;
                self.index = 0;
                self.state.generation += 1;
                self.state.samples = 0;
                self.state.missing_samples = 0;
                self.state.state = State::Starting;
                self.send(Command::Write(start_command()))
            }
            Action::Stop if self.state.state == State::Ready => {
                let _ = request.reply.try_send(Ok(()));
                return;
            }
            Action::Stop if self.state.state == State::Streaming => {
                self.state.state = State::Stopping;
                self.send(Command::StopAndDrain)
            }
            _ => Err(Error::InvalidState),
        };
        match result {
            Ok(()) => {
                self.pending = Some(Pending { request });
            }
            Err(error) => {
                if error != Error::InvalidState {
                    self.fault(error.clone());
                }
                self.publish();
                let _ = request.reply.try_send(Err(error));
            }
        }
    }

    fn event(&mut self, event: Event) -> Result<()> {
        match event {
            Event::Connected(_) => {}
            Event::SampleRate(rate) => {
                self.sample_rate_hz = rate;
                self.state.sample_rate_hz = rate;
            }
            Event::DeviceMetadata(metadata) => {
                if self.state.metadata.as_ref().is_none_or(|last| {
                    last.firmware != metadata.firmware || last.protocol != metadata.protocol
                }) {
                    self.configure_battery(&metadata);
                }
                self.state.metadata = Some(metadata);
                if self.state.state == State::Connecting {
                    self.state.state = State::Ready;
                    self.complete(Ok(()));
                }
            }
            Event::FrontendConfig(config) => self.frontend_report(config)?,
            Event::Started(result) => self.started(result),
            Event::Stopped(result) => self.stopped(result)?,
            Event::Frames(frames) => self.frames(frames)?,
            Event::EmgMagneticSample { result, .. } => {
                if let Some(pending) = &self.pending
                    && let Action::ReadMagnetic(out) = &pending.request.action
                {
                    match result {
                        Ok(sample) => {
                            let _ = out.try_send(Ok(sample));
                            self.complete(Ok(()));
                        }
                        Err(error) => {
                            let err = Error::Transport(error.to_string());
                            let _ = out.try_send(Err(err.clone()));
                            self.complete(Err(err));
                        }
                    }
                }
            }
            Event::Disconnected => return Err(Error::Disconnected),
            Event::Error(message) => return Err(Error::Transport(message)),
            event => self.control_event(event),
        }
        Ok(())
    }

    fn started(&mut self, result: std::result::Result<(), String>) {
        match result {
            Ok(()) => {
                if self.state.state == State::Starting {
                    self.state.state = State::Streaming;
                    self.complete(Ok(()));
                }
            }
            Err(message) => {
                if self.state.state == State::Starting {
                    self.state.state = State::Ready;
                    self.complete(Err(Error::Transport(message)));
                }
            }
        }
    }

    fn stopped(&mut self, result: std::result::Result<(), String>) -> Result<()> {
        match result {
            Ok(()) => {
                if self.state.state == State::Stopping {
                    self.state.state = State::Ready;
                    self.complete(Ok(()));
                }
                Ok(())
            }
            Err(message) => Err(Error::Transport(message)),
        }
    }

    fn frames(&mut self, frames: Vec<EegFrame>) -> Result<()> {
        if !matches!(
            self.state.state,
            State::Starting | State::Streaming | State::Stopping
        ) || frames.is_empty()
        {
            return Ok(());
        }
        let mut indices = Vec::with_capacity(frames.len());
        for frame in &frames {
            if self.previous.is_some_and(|previous| {
                let delta = frame.sequence.wrapping_sub(previous);
                delta == 0 || delta >= 0x8000_0000
            }) {
                return Err(Error::Transport(
                    "duplicate or backwards sample sequence".into(),
                ));
            }
            let gap = sequence_gap_size(self.previous, frame.sequence) as u64;
            if gap > 1_000_000 {
                return Err(Error::Transport(
                    "sample sequence gap exceeds 1000000".into(),
                ));
            }
            self.index += gap;
            self.state.missing_samples += gap;
            indices.push(self.index);
            self.index += 1;
            self.previous = Some(frame.sequence);
        }
        self.state.samples += frames.len() as u64;
        self.samples
            .try_send(Samples {
                generation: self.state.generation,
                frames,
                sample_indices: indices,
                received_at: Instant::now(),
                sample_rate_hz: self.sample_rate_hz,
            })
            .map_err(|_| Error::Overflow)?;
        Ok(())
    }

    fn tick(&mut self) -> Result<()> {
        let now = Instant::now();
        self.tick_controls(now);
        if self
            .pending
            .as_ref()
            .is_some_and(|pending| now >= pending.request.deadline)
        {
            if matches!(
                self.pending.as_ref().map(|p| &p.request.action),
                Some(Action::ReadMagnetic(_))
            ) {
                self.complete(Err(Error::Timeout));
                return Ok(());
            }
            return Err(Error::Timeout);
        }
        Ok(())
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::emg_sdk::{battery, imu};

    const WAIT: Duration = Duration::from_secs(2);

    fn metadata() -> DeviceMetadata {
        DeviceMetadata {
            firmware: "1.11.2".into(),
            hardware: "CH585F + ADS1298 (ID 0x92)".into(),
            protocol: "EMG BLE v10 / 8ch / 1000 Hz".into(),
            ..DeviceMetadata::default()
        }
    }

    fn frame(sequence: u32) -> EegFrame {
        EegFrame {
            sequence,
            values_uv: vec![0.0; 8],
            raw_counts: Some(vec![0; 8]),
            valid: true,
            mode: 0,
            status: Vec::new(),
            source_timestamp_ms: None,
            source_timestamp_us: None,
            triggers: Vec::new(),
        }
    }

    fn wait_until(condition: impl Fn() -> bool) {
        let deadline = Instant::now() + Duration::from_secs(2);
        while !condition() && Instant::now() < deadline {
            thread::sleep(Duration::from_millis(5));
        }
        assert!(condition(), "condition not reached within 2 s");
    }

    fn device_with_protocol(
        firmware: &str,
        protocol: &str,
        is_dongle: bool,
    ) -> (Device, Sender<Event>, Receiver<Command>) {
        let (command_tx, command_rx) = crossbeam_channel::unbounded();
        let (event_tx, event_rx) = crossbeam_channel::unbounded();
        let device = Device::from_transport(
            Transport {
                command: command_tx,
                events: event_rx,
            },
            is_dongle,
        );
        event_tx.send(Event::Connected("unit".into())).unwrap();
        event_tx.send(Event::SampleRate(1000)).unwrap();
        event_tx
            .send(Event::DeviceMetadata(DeviceMetadata {
                firmware: firmware.to_owned(),
                protocol: protocol.to_owned(),
                ..metadata()
            }))
            .unwrap();
        wait_until(|| device.snapshot().state == State::Ready);
        (device, event_tx, command_rx)
    }

    #[test]
    fn targeted_dongle_connection_keeps_battery_polling_active() {
        let (mut device, events, commands) = device_with_protocol(
            "1.11.36",
            "EMG BLE v10 / 8ch / 1000 Hz / Dongle USB 2.1.18 / MAC AA:BB:CC:DD:EE:FF",
            true,
        );
        match commands.recv_timeout(WAIT).unwrap() {
            Command::Write(bytes) => assert_eq!(bytes, [battery::GET_BATTERY]),
            other => panic!("expected GET_BATTERY poll, got {other:?}"),
        }
        assert_eq!(device.battery().label(Instant::now()), "电池 读取中…");
        let status = battery::Status {
            supported: true,
            valid: true,
            fault: false,
            saturated: false,
            millivolts: 4050,
            raw_adc: 2100,
            sample_counter: 3,
            age_ms: 120,
            adc_pin_mv: 2025,
        };
        events
            .send(Event::EmgBatteryStatus(Ok(status.clone())))
            .unwrap();
        wait_until(|| device.battery().status.is_some());
        assert_eq!(device.battery().status, Some(status));
        assert_eq!(device.battery().label(Instant::now()), "电池 4.05 V");
        device.close(WAIT).unwrap();
    }

    #[test]
    fn managed_session_streams_and_reads_magnetic_when_idle() {
        let (mut device, events, commands) =
            device_with_protocol("1.9.7", "EMG BLE v10 / 8ch / 1000 Hz", false);
        assert!(device.battery().error.is_some());

        thread::scope(|s| {
            s.spawn(|| {
                match commands.recv_timeout(WAIT).unwrap() {
                    Command::Write(bytes) => assert_eq!(bytes, [imu::GET_MAG]),
                    other => panic!("expected GET_MAG, got {other:?}"),
                }
                events
                    .send(Event::EmgMagneticSample {
                        result: Ok(imu::MagneticSample {
                            ut: [12.5, -6.25, 42.0],
                        }),
                        received_at: Instant::now(),
                    })
                    .unwrap();
            });
            let sample = device.read_magnetic(WAIT).unwrap();
            assert_eq!(sample.ut, [12.5, -6.25, 42.0]);
        });

        thread::scope(|s| {
            s.spawn(|| {
                match commands.recv_timeout(WAIT).unwrap() {
                    Command::Write(bytes) => assert_eq!(bytes, [crate::emg_sdk::ble::CMD_START]),
                    other => panic!("expected CMD_START, got {other:?}"),
                }
                events.send(Event::Started(Ok(()))).unwrap();
                events
                    .send(Event::Frames(vec![frame(10), frame(12)]))
                    .unwrap();
                assert!(matches!(
                    commands.recv_timeout(WAIT).unwrap(),
                    Command::StopAndDrain
                ));
                events.send(Event::Stopped(Ok(()))).unwrap();
            });
            device.start(WAIT).unwrap();
            let batch = device.read(WAIT).unwrap();
            assert_eq!(batch.sample_indices, vec![0, 2]);
            assert_eq!(batch.sample_rate_hz, 1000);
            device.stop(WAIT).unwrap();
        });
        assert_eq!(device.snapshot().missing_samples, 1);
        device.close(WAIT).unwrap();
    }
}

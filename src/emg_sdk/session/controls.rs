//! Optional CH585F board controls driven by the acquisition worker.
use super::*;
use crate::emg_sdk::{battery, imu};

#[derive(Default)]
pub(super) struct Controls {
    battery: battery::Controller,
    imu: imu::Controller,
}

fn lock(controls: &Mutex<Controls>) -> std::sync::MutexGuard<'_, Controls> {
    controls.lock().unwrap_or_else(|poison| poison.into_inner())
}

impl Device {
    /// Apply ADS1298 settings while acquisition is stopped.
    pub fn configure_frontend(&mut self, settings: Settings, timeout: Duration) -> Result<()> {
        self.request(Action::ConfigureFrontend(settings), timeout)
    }

    /// Latest battery reading, including board-reported age, availability and errors.
    pub fn battery(&self) -> battery::View {
        lock(&self.controls).battery.view.clone()
    }

    /// Latest confirmed IMU state, preview subscription outcome and six-axis preview history.
    pub fn imu(&self) -> imu::View {
        lock(&self.controls).imu.view.clone()
    }

    /// Read the board's actual IMU state, polling transitional states until stable.
    pub fn refresh_imu(&self, timeout: Duration) -> Result<()> {
        self.request(Action::RefreshImu, timeout)
    }

    /// Request IMU measurement ON/OFF and wait for board confirmation.
    pub fn set_imu(&self, enabled: bool, timeout: Duration) -> Result<()> {
        let deadline = Instant::now().checked_add(timeout).ok_or(Error::Timeout)?;
        let view = self.imu();
        if view.supported == Some(false) {
            return Err(Error::Transport(imu::Error::Unsupported.to_string()));
        }
        if !view.can_set()
            && let Err(error) = self.refresh_imu(timeout)
            && !self.imu().can_set()
        {
            return Err(error);
        }
        self.request(
            Action::SetImu(enabled),
            deadline.saturating_duration_since(Instant::now()),
        )
    }

    /// Read one idle MMC5603 magnetic sample while EMG streaming is stopped.
    pub fn read_magnetic(&self, timeout: Duration) -> Result<imu::MagneticSample> {
        if self.snapshot().state != State::Ready {
            return Err(Error::InvalidState);
        }
        let (tx, rx) = bounded(1);
        self.request(Action::ReadMagnetic(tx), timeout)?;
        rx.recv_timeout(timeout).map_err(|_| Error::Timeout)?
    }
}

impl Worker {
    pub(super) fn write_frontend(&mut self, settings: &Settings) -> Result<()> {
        self.state.config = None;
        for bytes in settings.commands() {
            self.send(Command::Write(bytes.to_vec()))?;
        }
        Ok(())
    }

    pub(super) fn frontend_report(&mut self, report: FrontendConfig) -> Result<()> {
        let pending = self
            .pending
            .as_ref()
            .and_then(|pending| match pending.request.action {
                Action::ConfigureFrontend(settings) => Some((settings, pending.request.deadline)),
                _ => None,
            });
        if pending.is_some_and(|(_, deadline)| Instant::now() >= deadline) {
            return Err(Error::Timeout);
        }

        let initial = !self.initial_frontend_received;
        let expected = pending.filter(|_| !initial).map(|(settings, _)| settings);
        frontend::verify_report(&report, expected.as_ref())
            .map_err(|error| Error::InvalidConfig(error.to_string()))?;
        self.initial_frontend_received = true;
        if initial && let Some((settings, _)) = pending {
            return self.write_frontend(&settings);
        }
        self.state.config = Some(report);
        if expected.is_some() {
            self.complete(Ok(()));
        }
        Ok(())
    }

    pub(super) fn configure_battery(&self, metadata: &DeviceMetadata) {
        lock(&self.controls).battery.configure(
            battery::capability(&metadata.firmware, &metadata.protocol, self.is_dongle),
            Instant::now(),
        );
    }

    pub(super) fn clear_controls(&self) {
        *lock(&self.controls) = Controls::default();
    }

    pub(super) fn begin_imu_request(&self, action: &Action) -> Result<()> {
        let mut controls = lock(&self.controls);
        if controls.imu.view.busy {
            return Err(Error::InvalidState);
        }
        let now = Instant::now();
        let command = match action {
            Action::RefreshImu => controls.imu.probe(now),
            Action::SetImu(enabled) => controls.imu.set(*enabled, now).map_err(Error::Transport)?,
            _ => return Err(Error::InvalidState),
        };
        if let Err(error) = self.send(Command::Write(command)) {
            controls.imu.send_failed(error.to_string());
            return Err(error);
        }
        Ok(())
    }

    pub(super) fn control_event(&self, event: Event) {
        let now = Instant::now();
        match event {
            Event::EmgBatteryStatus(result) => lock(&self.controls).battery.receive(result, now),
            Event::EmgImuStatus { command, result } => {
                lock(&self.controls).imu.receive(command, result, now)
            }
            Event::EmgImuStreamStatus(result) => {
                let mut controls = lock(&self.controls);
                if controls.imu.view.is_measuring() {
                    controls.imu.view.stream = Some(result);
                }
            }
            Event::EmgImuSample {
                sample,
                received_at,
            } => lock(&self.controls).imu.receive_sample(sample, received_at),
            _ => {}
        }
    }

    pub(super) fn tick_controls(&mut self, now: Instant) {
        if !matches!(self.state.state, State::Ready | State::Streaming) {
            return;
        }
        let mut controls = lock(&self.controls);
        if let Some(command) = controls.imu.tick(now)
            && let Err(error) = self.send(Command::Write(command))
        {
            controls.imu.send_failed(error.to_string());
        }
        let can_poll = !controls.imu.view.busy && self.pending.is_none();
        if let Some(command) = controls.battery.tick(now, can_poll)
            && let Err(error) = self.send(Command::Write(command))
        {
            controls
                .battery
                .fail(battery::Error::Transport(error.to_string()));
        }
        if let Some(pending) = &self.pending
            && matches!(
                pending.request.action,
                Action::RefreshImu | Action::SetImu(_)
            )
        {
            let result = if now >= pending.request.deadline {
                Err(Error::Timeout)
            } else if controls.imu.view.busy {
                return;
            } else if let Some(reason) = &controls.imu.view.error {
                Err(Error::Transport(reason.clone()))
            } else {
                Ok(())
            };
            drop(controls);
            self.complete(result);
        }
    }
}

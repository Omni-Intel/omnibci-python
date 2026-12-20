//! Thin ESB dongle discovery and board-selection adapter over omnibci-sdk.
use omnibci_sdk::{
    discovery::{
        Cancellation, Candidate, DongleBoardOwner, Link,
        dongle::{Dongle, Mode},
        usb_candidates,
    },
    session::{Error, Stm32Device},
    stm32::{Configuration, spawn_selected_dongle},
};
use std::{
    sync::mpsc,
    thread::{self, JoinHandle},
    time::{Duration, Instant},
};

// SDK probes poll a cancellation token during their own retries. One timer covers
// the whole request, even when a scan contains several receivers.
struct Deadline {
    deadline: Instant,
    cancel: Cancellation,
    stop: mpsc::Sender<()>,
    worker: Option<JoinHandle<()>>,
}

impl Deadline {
    fn start(timeout: Duration) -> Result<Self, Error> {
        let deadline = Instant::now()
            .checked_add(timeout)
            .ok_or_else(|| Error::InvalidConfig("ESB timeout overflow".into()))?;
        let cancel = Cancellation::default();
        let worker_cancel = cancel.clone();
        let (stop, signal) = mpsc::channel();
        let worker = thread::Builder::new()
            .name("omnibci-esb-deadline".into())
            .spawn(move || {
                let remaining = deadline.saturating_duration_since(Instant::now());
                if signal.recv_timeout(remaining) == Err(mpsc::RecvTimeoutError::Timeout) {
                    worker_cancel.cancel();
                }
            })
            .map_err(|error| {
                Error::Transport(format!("failed to start ESB deadline timer: {error}"))
            })?;
        Ok(Self {
            deadline,
            cancel,
            stop,
            worker: Some(worker),
        })
    }

    fn remaining(&self) -> Result<Duration, Error> {
        let remaining = self.deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() || self.cancel.is_cancelled() {
            return Err(Error::Timeout);
        }
        Ok(remaining)
    }

    fn finish(self) -> Result<Duration, Error> {
        let deadline = self.deadline;
        // Include timer shutdown in the budget passed to the session.
        drop(self);
        deadline
            .checked_duration_since(Instant::now())
            .filter(|remaining| !remaining.is_zero())
            .ok_or(Error::Timeout)
    }

    fn probe<T>(
        &self,
        operation: impl FnOnce(&Cancellation) -> Result<T, String>,
    ) -> Result<T, Error> {
        self.remaining()?;
        let result = operation(&self.cancel);
        // Cancellation can surface as a transport error. A late success also
        // counts as a timeout, including the last scan in a discovery request.
        self.remaining()?;
        result.map_err(Error::Transport)
    }
}

impl Drop for Deadline {
    fn drop(&mut self) {
        let _ = self.stop.send(());
        if let Some(worker) = self.worker.take() {
            let _ = worker.join();
        }
    }
}

pub(crate) fn parse_esb_address(address: &str) -> Result<(&str, Option<u64>), Error> {
    let (port, query) = match address.split_once('?') {
        Some((port, query)) => (port, Some(query)),
        None => (address, None),
    };
    if port.is_empty() {
        return Err(Error::InvalidConfig(
            "ESB endpoint must be esb://PORT or esb://PORT?board=<16-hex-id>".into(),
        ));
    }
    let Some(query) = query else {
        return Ok((port, None));
    };
    let Some(hex) = query.strip_prefix("board=") else {
        return Err(Error::InvalidConfig(
            "ESB endpoint query must be ?board=<16-hex-id>".into(),
        ));
    };
    if hex.len() != 16 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(Error::InvalidConfig(
            "ESB board ID must be a 16-character hexadecimal string".into(),
        ));
    }
    let id = u64::from_str_radix(hex, 16)
        .map_err(|_| Error::InvalidConfig("invalid ESB board ID".into()))?;
    if id == 0 {
        return Err(Error::InvalidConfig("ESB board ID must be non-zero".into()));
    }
    Ok((port, Some(id)))
}

fn eligible(candidate: &Candidate) -> bool {
    candidate.link == Link::Esb
        && !candidate.key.is_empty()
        && candidate
            .usb
            .as_ref()
            .is_some_and(|u| u.is_e73_dongle() && !u.maintenance())
}

fn receiver_list(candidates: Vec<Candidate>) -> serde_json::Value {
    serde_json::Value::Array(candidates.into_iter().filter(eligible).map(|candidate|{
        let usb=candidate.usb.as_ref().expect("eligible receiver has a descriptor");
        serde_json::json!({"port":candidate.key,"name":candidate.name,"vid":usb.vid,"pid":usb.pid})
    }).collect())
}

/// OS descriptors only. Never open the CDC handle or acquire a radio lease here.
pub(crate) fn list_dongles() -> Result<serde_json::Value, Error> {
    usb_candidates()
        .map(receiver_list)
        .map_err(Error::Transport)
}

fn find_esb_candidate_in(candidates: Vec<Candidate>, port: &str) -> Result<Candidate, Error> {
    candidates
        .into_iter()
        .find(|candidate| {
            eligible(candidate)
                && if cfg!(windows) {
                    candidate.key.eq_ignore_ascii_case(port)
                } else {
                    candidate.key == port
                }
        })
        .ok_or_else(|| Error::InvalidConfig(format!("ESB dongle not found on serial port {port}")))
}

fn owner_name(owner: DongleBoardOwner) -> &'static str {
    match owner {
        DongleBoardOwner::Idle => "idle",
        DongleBoardOwner::Ble => "ble",
        DongleBoardOwner::Esb => "esb",
        DongleBoardOwner::Draining => "draining",
    }
}

pub(crate) fn discover_dongles(timeout: Duration) -> Result<serde_json::Value, Error> {
    let deadline = Deadline::start(timeout)?;
    let candidates = deadline.probe(|_| usb_candidates())?;
    let mut dongles = Vec::new();
    for candidate in candidates.into_iter().filter(eligible) {
        let (mode, firmware_version) =
            deadline.probe(|cancel| Dongle::open_with_version(&candidate, cancel))?;
        let (mode_name, boards) = match mode {
            Mode::Search(dongle) => {
                let scanned = deadline.probe(|cancel| dongle.scan_boards(cancel))?;
                let boards = scanned
                    .into_iter()
                    .map(|board| {
                        serde_json::json!({
                            "id": format!("{:016X}", board.id),
                            "port": candidate.key,
                            "rssi_dbm": board.rssi_dbm,
                            "owner": board.owner.map(owner_name),
                        })
                    })
                    .collect::<Vec<_>>();
                ("search", boards)
            }
            Mode::Bound => ("bound", Vec::new()),
            Mode::Legacy => ("legacy", Vec::new()),
        };
        dongles.push(serde_json::json!({
            "port": candidate.key,
            "mode": mode_name,
            "firmware_version": firmware_version,
            "boards": boards,
        }));
    }
    deadline.finish()?;
    Ok(serde_json::Value::Array(dongles))
}

pub(crate) fn connect(address: &str, timeout: Duration) -> Result<Stm32Device, Error> {
    let (port, board_id) = parse_esb_address(address)?;
    let deadline = Deadline::start(timeout)?;
    let candidates = deadline.probe(|_| usb_candidates())?;
    let candidate = find_esb_candidate_in(candidates, port)?;
    let (mode, _) = deadline.probe(|cancel| Dongle::open_with_version(&candidate, cancel))?;
    match mode {
        Mode::Search(dongle) => {
            let Some(id) = board_id else {
                return Err(Error::InvalidConfig(
                    "ESB dongle is in search mode; specify a board with esb://PORT?board=<16-hex-id>"
                        .into(),
                ));
            };
            let identity = deadline.probe(|cancel| dongle.identify(id, cancel))?;
            // The managed session owns its timeout and a separate live token.
            Stm32Device::connect_with_driver(
                deadline.finish()?,
                move |commands, sink| {
                    spawn_selected_dongle(
                        dongle,
                        candidate,
                        identity,
                        Configuration::default(),
                        commands,
                        sink,
                        Cancellation::default(),
                    )
                },
                None,
            )
        }
        Mode::Bound | Mode::Legacy => {
            if board_id.is_some() {
                return Err(Error::InvalidConfig(
                    "ESB dongle is bound/legacy and does not support selecting a board ID; connect with esb://PORT"
                        .into(),
                ));
            }
            Stm32Device::connect("serial", &candidate.key, deadline.finish()?)
        }
    }
}

#[cfg(test)]
mod tests;

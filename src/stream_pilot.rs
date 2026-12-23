//! Explicit H563 wireless rate reads/writes and USB/radio ODSP stream pilots.
use crate::error::InvalidStateError;
use pyo3::{exceptions::PyValueError, prelude::*};

fn parse_uid(uid: &str) -> PyResult<[u8; 16]> {
    if uid.len() != 32 || !uid.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(PyValueError::new_err("invalid 32-hex H563 UID"));
    }
    let v = u128::from_str_radix(uid, 16)
        .map_err(|_| PyValueError::new_err("invalid 32-hex H563 UID"))?;
    if v == 0 || v == u128::MAX {
        return Err(PyValueError::new_err("unprovisioned H563 UID"));
    }
    Ok(v.to_be_bytes())
}

fn parse_peer(raw: &str) -> PyResult<u64> {
    if raw.len() != 16 || !raw.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(PyValueError::new_err("invalid 16-hex E73 peer UID"));
    }
    let v = u64::from_str_radix(raw, 16)
        .map_err(|_| PyValueError::new_err("invalid 16-hex E73 peer UID"))?;
    if matches!(v, 0 | u64::MAX) {
        return Err(PyValueError::new_err("unprovisioned E73 peer UID"));
    }
    Ok(v)
}

#[pyfunction]
pub(crate) fn read_radio_rate_json(
    py: Python<'_>,
    transport: String,
    key: String,
    peer: Option<String>,
    timeout: f64,
) -> PyResult<String> {
    if key.trim().is_empty() {
        return Err(PyValueError::new_err("provide a non-empty radio key"));
    }
    let expected_peer = match transport.as_str() {
        "esb" => Some(parse_peer(
            peer.as_deref()
                .ok_or_else(|| PyValueError::new_err("ESB requires an explicit 16-hex peer"))?,
        )?),
        "ble" => peer.as_deref().map(parse_peer).transpose()?,
        _ => return Err(PyValueError::new_err("transport must be 'esb' or 'ble'")),
    };
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_radio_pilots))]
    {
        let _ = (py, expected_peer, timeout);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks wireless ODCP rate pilots",
        ))
    }
    #[cfg(sdk_radio_pilots)]
    py.detach(move || inner::read_rate(&transport, &key, expected_peer, timeout))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub(crate) fn set_radio_rate_pilot_json(
    py: Python<'_>,
    transport: String,
    key: String,
    expected_uid: String,
    expected_sps: u16,
    new_sps: u16,
    peer: Option<String>,
    qualified_pilot: bool,
    timeout: f64,
) -> PyResult<String> {
    let uid = parse_uid(&expected_uid)?;
    if !qualified_pilot
        || key.trim().is_empty()
        || expected_sps == new_sps
        || !matches!(expected_sps, 250 | 500 | 1000)
        || !matches!(new_sps, 250 | 500 | 1000)
    {
        return Err(PyValueError::new_err(
            "confirm qualified_pilot, endpoint key and valid distinct rates",
        ));
    }
    let expected_peer = match transport.as_str() {
        "esb" => Some(parse_peer(
            peer.as_deref()
                .ok_or_else(|| PyValueError::new_err("ESB requires an explicit 16-hex peer"))?,
        )?),
        "ble" => peer.as_deref().map(parse_peer).transpose()?,
        _ => return Err(PyValueError::new_err("transport must be 'esb' or 'ble'")),
    };
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_radio_pilots))]
    {
        let _ = (py, uid, expected_peer, timeout);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks wireless ODCP rate pilots",
        ))
    }
    #[cfg(sdk_radio_pilots)]
    py.detach(move || {
        inner::set_rate(
            &transport,
            &key,
            uid,
            expected_sps,
            new_sps,
            expected_peer,
            timeout,
        )
    })
}

#[pyfunction]
pub(crate) fn capture_usb_stream_pilot_json(
    py: Python<'_>,
    port: String,
    expected_uid: String,
    duration_s: f64,
    controlled_start: bool,
    qualified_pilot: bool,
) -> PyResult<String> {
    let uid = parse_uid(&expected_uid)?;
    if !controlled_start
        || !qualified_pilot
        || port.trim().is_empty()
        || port.trim() != port
        || port.contains('\0')
    {
        return Err(PyValueError::new_err(
            "confirm controlled_start, qualified_pilot and port",
        ));
    }
    let duration = crate::config::duration(duration_s)?;
    #[cfg(not(sdk_radio_pilots))]
    {
        let _ = (py, uid, duration);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks USB ODSP stream pilots",
        ))
    }
    #[cfg(sdk_radio_pilots)]
    py.detach(move || inner::capture_usb(&port, uid, duration))
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub(crate) fn capture_radio_stream_pilot_json(
    py: Python<'_>,
    transport: String,
    key: String,
    expected_uid: String,
    duration_s: f64,
    peer: Option<String>,
    qualified_pilot: bool,
    timeout: f64,
) -> PyResult<String> {
    let uid = parse_uid(&expected_uid)?;
    if !qualified_pilot || key.trim().is_empty() {
        return Err(PyValueError::new_err(
            "confirm qualified_pilot and endpoint key",
        ));
    }
    let expected_peer = match transport.as_str() {
        "esb" => Some(parse_peer(
            peer.as_deref()
                .ok_or_else(|| PyValueError::new_err("ESB requires an explicit 16-hex peer"))?,
        )?),
        "ble" => peer.as_deref().map(parse_peer).transpose()?,
        _ => return Err(PyValueError::new_err("transport must be 'esb' or 'ble'")),
    };
    let duration = crate::config::duration(duration_s)?;
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_radio_pilots))]
    {
        let _ = (py, uid, expected_peer, duration, timeout);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks wireless ODSP stream pilots",
        ))
    }
    #[cfg(sdk_radio_pilots)]
    py.detach(move || inner::capture_radio(&transport, &key, uid, expected_peer, duration, timeout))
}

#[cfg(sdk_radio_pilots)]
mod inner {
    use super::*;
    use crate::error::{DisconnectedError, TransportError};
    use omnibci_sdk::{
        discovery::{
            self, Board, Cancellation, Link, UsbInputBoundary, UsbStreamReport,
            radio::{
                self, RADIO_STREAM_FEATURES, RadioRateReport, RadioStreamReport,
                SelectedRadioStream,
            },
        },
        protocol::{
            odcp::{Carrier, Progress, op},
            oddp::{DeviceUid, feature::SAMPLE_RATE},
            odsp::{FrozenCounters, MissingRanges, Report},
        },
    };
    use std::time::Duration;

    fn transport_err(e: impl std::fmt::Display) -> PyErr {
        TransportError::new_err(e.to_string())
    }

    fn choose(
        list: Vec<discovery::Candidate>,
        key: &str,
        link: Link,
    ) -> PyResult<discovery::Candidate> {
        let mut iter = list.into_iter().filter(|c| c.key == key && c.link == link);
        let first = iter
            .next()
            .ok_or_else(|| DisconnectedError::new_err("selected endpoint missing"))?;
        if iter.next().is_some() {
            return Err(InvalidStateError::new_err("ambiguous endpoint candidate"));
        }
        Ok(first)
    }

    fn report_json(r: &Report, c: &FrozenCounters, m: &MissingRanges) -> serde_json::Value {
        serde_json::json!({
            "allocated": c.allocated.to_string(),
            "source_dropped": c.source_dropped.to_string(),
            "queue_dropped": c.queue_dropped.to_string(),
            "retransmitted": c.retransmitted.to_string(),
            "emitted": c.terminal.emitted.to_string(),
            "unique": r.unique.to_string(),
            "duplicates": r.repeated.to_string(),
            "sent_not_received": r.sent_not_received.unwrap_or(0).to_string(),
            "source_missing": r.source_missing.unwrap_or(0).to_string(),
            "missing_ranges": m.ranges.iter().map(|range| (range.start.to_string(), range.end.to_string())).collect::<Vec<_>>(),
            "ranges_truncated": m.truncated,
        })
    }

    fn encode_rate(
        transport: &str,
        key: &str,
        uid: DeviceUid,
        requested: u16,
        report: RadioRateReport,
    ) -> String {
        let state = match report.progress {
            Progress::Completed if report.result.is_ok() => "verified",
            Progress::NotSent => "not_sent",
            Progress::Rejected(_) => "rejected",
            _ => "unknown",
        };
        let applied = report.result.ok();
        serde_json::json!({
            "transport": transport,
            "key": key,
            "uid": uid.to_string(),
            "requested_sps": requested,
            "state": state,
            "baseline_sps": report.baseline.map(|b| b.sps),
            "baseline_revision": report.baseline.map(|b| b.revision),
            "applied_sps": applied.map(|v| v.sps),
            "applied_revision": applied.map(|v| v.revision),
            "pending_txid": report.pending_txid.map(|id| id.to_string()),
            "closed": report.close.map(|v| v.is_ok()),
            "error": report.result.err().map(|e| e.to_string()),
            "close_error": report.close.and_then(Result::err).map(|e| e.to_string()),
        })
        .to_string()
    }

    fn encode_usb_stream(port: &str, uid: DeviceUid, sps: u16, r: &UsbStreamReport) -> String {
        serde_json::json!({
            "port": port,
            "uid": uid.to_string(),
            "sample_rate_hz": sps,
            "stopped_applicable": r.stopped.applicable,
            "sd_closed": r.stopped.file_closed(),
            "eeg": report_json(&r.eeg, &r.eeg_counters, &r.eeg_missing),
            "events": report_json(&r.events, &r.event_counters, &r.event_missing),
            "sample_span_us": r.timing.sample_span_us.map(|v| v.to_string()),
            "sample_discontinuities": r.timing.sample_discontinuities.to_string(),
            "matched_anchors": r.timing.matched_anchors.to_string(),
            "unknown_anchors": r.timing.unknown_anchors.to_string(),
            "conflicting_anchors": r.timing.conflicting_anchors.to_string(),
            "event_time_reversals": r.timing.event_time_reversals.to_string(),
            "queue_overflow": r.queue_overflow.to_string(),
            "event_queue_overflow": r.event_queue_overflow.to_string(),
            "crc_errors": r.crc_errors.to_string(),
            "sync_bytes_discarded": r.sync_bytes_discarded.to_string(),
            "trailing_partial": r.trailing_partial,
            "start_reconciled": r.start_reconciled,
            "stop_reconciled": r.stop_reconciled,
        })
        .to_string()
    }

    fn encode_radio_stream(
        transport: &str,
        key: &str,
        uid: DeviceUid,
        sps: u16,
        r: &RadioStreamReport,
    ) -> String {
        serde_json::json!({
            "transport": transport,
            "key": key,
            "uid": uid.to_string(),
            "sample_rate_hz": sps,
            "stopped_applicable": r.stopped.applicable,
            "sd_closed": r.stopped.file_closed(),
            "eeg": report_json(&r.eeg, &r.eeg_counters, &r.eeg_missing),
            "events": report_json(&r.events, &r.event_counters, &r.event_missing),
            "sample_span_us": r.timing.sample_span_us.map(|v| v.to_string()),
            "sample_discontinuities": r.timing.sample_discontinuities.to_string(),
            "matched_anchors": r.timing.matched_anchors.to_string(),
            "unknown_anchors": r.timing.unknown_anchors.to_string(),
            "conflicting_anchors": r.timing.conflicting_anchors.to_string(),
            "event_time_reversals": r.timing.event_time_reversals.to_string(),
            "queue_overflow": r.queue_overflow.to_string(),
            "event_queue_overflow": r.event_queue_overflow.to_string(),
            "crc_errors": r.crc_errors.to_string(),
            "sync_bytes_discarded": r.sync_bytes_discarded.to_string(),
            "trailing_partial": r.trailing_partial,
            "ble_lost": r.ble_lost.to_string(),
            "ble_duplicates": r.ble_duplicates.to_string(),
            "start_reconciled": r.start_reconciled,
            "stop_reconciled": r.stop_reconciled,
            "post_idle": r.post_idle,
        })
        .to_string()
    }

    fn read_rate_on<C: radio::SelectedRadioControl>(
        ch: &mut C,
        transport: &str,
        key: &str,
        expected_peer: Option<u64>,
        cancel: &Cancellation,
        timeout: Duration,
    ) -> PyResult<String> {
        let b = ch
            .binding()
            .ok_or_else(|| InvalidStateError::new_err("no verified radio binding"))?;
        if expected_peer.is_some_and(|p| p != b.e73_id) {
            return Err(InvalidStateError::new_err("radio peer mismatch"));
        }
        let live =
            radio::inspect_selected_radio_typed(ch, b.e73_id, &[SAMPLE_RATE], cancel, timeout)
                .map_err(transport_err)?;
        let rate = radio::read_selected_radio_rate_typed(ch, &live, b.e73_id, cancel, timeout)
            .map_err(transport_err)?;
        Ok(serde_json::json!({
            "transport": transport,
            "key": key,
            "peer": format!("{:016X}", b.e73_id),
            "uid": live.board_uid().map(|u| u.to_string()),
            "revision": rate.revision,
            "sps": rate.sps,
        })
        .to_string())
    }

    pub(super) fn read_rate(
        transport: &str,
        key: &str,
        expected_peer: Option<u64>,
        timeout: Duration,
    ) -> PyResult<String> {
        let cancel = Cancellation::default();
        match transport {
            "esb" => {
                let peer = expected_peer
                    .ok_or_else(|| PyValueError::new_err("ESB requires an explicit 16-hex peer"))?;
                let c = choose(
                    discovery::usb_candidates_typed().map_err(transport_err)?,
                    key,
                    Link::Esb,
                )?;
                let mut ch = radio::open_selected_esb_typed(&c, peer, &cancel, timeout)
                    .map_err(transport_err)?;
                read_rate_on(&mut ch, transport, key, expected_peer, &cancel, timeout)
            }
            "ble" => {
                let c = choose(
                    discovery::ble_candidates_typed(&cancel).map_err(transport_err)?,
                    key,
                    Link::Ble,
                )?;
                let mut ch = radio::open_e73_ble_typed(&c, None, &cancel, timeout)
                    .map_err(transport_err)?;
                read_rate_on(&mut ch, transport, key, expected_peer, &cancel, timeout)
            }
            _ => Err(PyValueError::new_err("transport must be 'esb' or 'ble'")),
        }
    }

    #[allow(clippy::too_many_arguments)]
    fn set_rate_on<C: radio::SelectedRadioControl>(
        ch: &mut C,
        transport: &str,
        key: &str,
        expected_uid: DeviceUid,
        expected_sps: u16,
        new_sps: u16,
        expected_peer: Option<u64>,
        cancel: &Cancellation,
        timeout: Duration,
    ) -> PyResult<String> {
        let b = ch
            .binding()
            .ok_or_else(|| InvalidStateError::new_err("no verified radio binding"))?;
        if expected_peer.is_some_and(|p| p != b.e73_id) {
            return Err(InvalidStateError::new_err("radio peer mismatch"));
        }
        let live =
            radio::inspect_selected_radio_typed(ch, b.e73_id, &[SAMPLE_RATE], cancel, timeout)
                .map_err(transport_err)?;
        let mut pilot =
            radio::open_selected_radio_rate_pilot_typed(ch, &live, b.e73_id, cancel, timeout)
                .map_err(transport_err)?;
        let report = pilot
            .change_rate(expected_uid, expected_sps, new_sps)
            .map_err(|e| InvalidStateError::new_err(format!("radio rate pilot aborted: {e}")))?;
        Ok(encode_rate(transport, key, expected_uid, new_sps, report))
    }

    pub(super) fn set_rate(
        transport: &str,
        key: &str,
        uid: [u8; 16],
        expected_sps: u16,
        new_sps: u16,
        expected_peer: Option<u64>,
        timeout: Duration,
    ) -> PyResult<String> {
        let cancel = Cancellation::default();
        let expected_uid =
            DeviceUid::from_bytes(uid).map_err(|e| PyValueError::new_err(e.to_string()))?;
        match transport {
            "esb" => {
                let peer = expected_peer
                    .ok_or_else(|| PyValueError::new_err("ESB requires an explicit 16-hex peer"))?;
                let c = choose(
                    discovery::usb_candidates_typed().map_err(transport_err)?,
                    key,
                    Link::Esb,
                )?;
                let mut ch = radio::open_selected_esb_typed(&c, peer, &cancel, timeout)
                    .map_err(transport_err)?;
                set_rate_on(
                    &mut ch,
                    transport,
                    key,
                    expected_uid,
                    expected_sps,
                    new_sps,
                    expected_peer,
                    &cancel,
                    timeout,
                )
            }
            "ble" => {
                let c = choose(
                    discovery::ble_candidates_typed(&cancel).map_err(transport_err)?,
                    key,
                    Link::Ble,
                )?;
                let mut ch = radio::open_e73_ble_typed(&c, None, &cancel, timeout)
                    .map_err(transport_err)?;
                set_rate_on(
                    &mut ch,
                    transport,
                    key,
                    expected_uid,
                    expected_sps,
                    new_sps,
                    expected_peer,
                    &cancel,
                    timeout,
                )
            }
            _ => Err(PyValueError::new_err("transport must be 'esb' or 'ble'")),
        }
    }

    pub(super) fn capture_usb(port: &str, uid: [u8; 16], duration: Duration) -> PyResult<String> {
        let expected = DeviceUid::from_bytes(uid).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let candidate = choose(
            discovery::usb_candidates_typed().map_err(transport_err)?,
            port,
            Link::Usb,
        )?;
        if candidate.hint != Some(Board::Stm32) {
            return Err(InvalidStateError::new_err("select one H563 Data CDC port"));
        }
        let ops = [
            op::OPEN_SESSION,
            op::CLOSE_SESSION,
            op::KEEP_ALIVE,
            op::GET_STATE,
            op::GET_TRANSACTION,
            op::START,
            op::STOP,
            op::GET_STATISTICS,
        ];
        let carrier = Carrier {
            request_limit: 64,
            reply_limit: 38,
            operations: ops.iter().fold(0, |mask, n| mask | 1u64 << n),
            isolated: true,
            replies_ready: true,
        };
        let cancel = Cancellation::default();
        let mut pilot = discovery::open_h563_stream_pilot_typed(
            &candidate,
            UsbInputBoundary::ControlledStart,
            carrier,
            &cancel,
            Duration::from_secs(20),
        )
        .map_err(transport_err)?;
        let sps = pilot.sample_rate();
        let report = pilot
            .capture(expected, duration, |_| {})
            .map_err(|e| InvalidStateError::new_err(format!("USB stream pilot failed: {e}")))?;
        Ok(encode_usb_stream(port, expected, sps, &report))
    }

    #[allow(clippy::too_many_arguments)]
    fn capture_radio_on<C: SelectedRadioStream>(
        ch: &mut C,
        transport: &str,
        key: &str,
        expected: DeviceUid,
        expected_peer: Option<u64>,
        duration: Duration,
        cancel: &Cancellation,
        timeout: Duration,
    ) -> PyResult<String> {
        let b = ch
            .binding()
            .ok_or_else(|| InvalidStateError::new_err("no verified radio binding"))?;
        if expected_peer.is_some_and(|p| p != b.e73_id) {
            return Err(InvalidStateError::new_err("radio peer mismatch"));
        }
        let live = radio::inspect_selected_radio_typed(
            ch,
            b.e73_id,
            RADIO_STREAM_FEATURES,
            cancel,
            timeout,
        )
        .map_err(transport_err)?;
        let mut pilot =
            radio::open_selected_radio_stream_pilot_typed(ch, &live, b.e73_id, cancel, timeout)
                .map_err(transport_err)?;
        let sps = pilot.sample_rate();
        let report = pilot
            .capture(expected, duration, |_| {})
            .map_err(|e| InvalidStateError::new_err(format!("radio stream pilot failed: {e}")))?;
        Ok(encode_radio_stream(transport, key, expected, sps, &report))
    }

    pub(super) fn capture_radio(
        transport: &str,
        key: &str,
        uid: [u8; 16],
        expected_peer: Option<u64>,
        duration: Duration,
        timeout: Duration,
    ) -> PyResult<String> {
        let cancel = Cancellation::default();
        let expected =
            DeviceUid::from_bytes(uid).map_err(|e| PyValueError::new_err(e.to_string()))?;
        match transport {
            "esb" => {
                let peer = expected_peer
                    .ok_or_else(|| PyValueError::new_err("ESB requires an explicit 16-hex peer"))?;
                let c = choose(
                    discovery::usb_candidates_typed().map_err(transport_err)?,
                    key,
                    Link::Esb,
                )?;
                let mut ch = radio::open_selected_esb_typed(&c, peer, &cancel, timeout)
                    .map_err(transport_err)?;
                capture_radio_on(
                    &mut ch,
                    transport,
                    key,
                    expected,
                    expected_peer,
                    duration,
                    &cancel,
                    timeout,
                )
            }
            "ble" => {
                let c = choose(
                    discovery::ble_candidates_typed(&cancel).map_err(transport_err)?,
                    key,
                    Link::Ble,
                )?;
                let mut ch = radio::open_e73_ble_typed(&c, None, &cancel, timeout)
                    .map_err(transport_err)?;
                capture_radio_on(
                    &mut ch,
                    transport,
                    key,
                    expected,
                    expected_peer,
                    duration,
                    &cancel,
                    timeout,
                )
            }
            _ => Err(PyValueError::new_err("transport must be 'esb' or 'ble'")),
        }
    }
}

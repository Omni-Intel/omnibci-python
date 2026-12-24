//! Explicit, single-target bench writes. No legacy port or radio fallback.
use crate::error::InvalidStateError;
use pyo3::{exceptions::PyValueError, prelude::*};

fn uid_bytes(uid: &str) -> Option<[u8; 16]> {
    if uid.len() != 32 || !uid.bytes().all(|b| b.is_ascii_hexdigit()) {
        return None;
    }
    let b = u128::from_str_radix(uid, 16).ok()?;
    (b != 0 && b != u128::MAX).then(|| b.to_be_bytes())
}

#[pyfunction]
pub(crate) fn set_usb_rate_pilot_json(
    py: Python<'_>,
    port: String,
    expected_uid: String,
    expected_sps: u16,
    new_sps: u16,
    controlled_start: bool,
    qualified_pilot: bool,
) -> PyResult<String> {
    let uid = uid_bytes(&expected_uid).ok_or_else(|| PyValueError::new_err("invalid H563 UID"))?;
    if !controlled_start
        || !qualified_pilot
        || port.trim().is_empty()
        || port.trim() != port
        || port.contains('\0')
        || expected_sps == new_sps
        || !matches!(expected_sps, 250 | 500 | 1000)
        || !matches!(new_sps, 250 | 500 | 1000)
    {
        return Err(PyValueError::new_err(
            "confirm the USB pilot, controlled startup, port and rates",
        ));
    }
    #[cfg(not(sdk_usb_rate_pilot))]
    {
        let _ = (py, uid);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks the guarded H563 USB rate pilot",
        ))
    }
    #[cfg(sdk_usb_rate_pilot)]
    py.detach(move || pilot::run(port, uid, expected_sps, new_sps))
}

#[cfg(sdk_usb_rate_pilot)]
mod pilot {
    use super::*;
    use crate::error::{DisconnectedError, TransportError};
    use omnibci_sdk::{
        discovery::{self, Board, Cancellation, Link, UsbInputBoundary, UsbRateReport},
        protocol::{
            odcp::{Carrier, Progress, op},
            oddp::DeviceUid,
        },
    };
    use std::time::Duration;

    pub(super) fn run(
        port: String,
        uid: [u8; 16],
        baseline: u16,
        requested: u16,
    ) -> PyResult<String> {
        let expected =
            DeviceUid::from_bytes(uid).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let transport = |e: omnibci_sdk::error::Error| TransportError::new_err(e.to_string());
        let mut found = discovery::usb_candidates_typed()
            .map_err(transport)?
            .into_iter()
            .filter(|c| c.key == port && c.link == Link::Usb);
        let candidate = found
            .next()
            .ok_or_else(|| DisconnectedError::new_err("USB port not present"))?;
        if found.next().is_some() || candidate.hint != Some(Board::Stm32) {
            return Err(InvalidStateError::new_err("select one H563 Data CDC port"));
        }
        // The caller confirms the bench carrier. ODDP must independently
        // negotiate this grant on the selected connection before OPEN.
        let ops = [
            op::OPEN_SESSION,
            op::CLOSE_SESSION,
            op::KEEP_ALIVE,
            op::GET_STATE,
            op::GET_TRANSACTION,
            op::GET_VALUE,
            op::SET_VALUE,
        ];
        let carrier = Carrier {
            request_limit: 64,
            reply_limit: 38,
            operations: ops.iter().fold(0, |mask, n| mask | 1u64 << n),
            isolated: true,
            replies_ready: true,
        };
        let cancel = Cancellation::default();
        let mut pilot = discovery::open_h563_rate_pilot_typed(
            &candidate,
            UsbInputBoundary::ControlledStart,
            carrier,
            &cancel,
            Duration::from_secs(20),
        )
        .map_err(transport)?;
        let report = pilot
            .change_rate(expected, baseline, requested)
            .map_err(|e| InvalidStateError::new_err(format!("pilot stopped before SET: {e}")))?;
        Ok(encode(&port, expected, requested, report))
    }

    #[test]
    fn wire_ids_and_close_failures_are_independent_of_write_evidence() {
        use omnibci_sdk::protocol::{WireError, odcp::Rate};
        let uid =
            DeviceUid::from_bytes(uid_bytes("000102030405060708090a0b0c0d0e0f").unwrap()).unwrap();
        let encode_report = |report| {
            serde_json::from_str::<serde_json::Value>(&encode("COM3", uid, 500, report)).unwrap()
        };
        let mut r = UsbRateReport {
            baseline: Some(Rate {
                revision: 1,
                sps: 250,
            }),
            progress: Progress::Unknown,
            result: Err(WireError::Stale),
            pending_txid: Some(u64::MAX),
            close: None,
        };
        let pending = encode_report(r);
        assert_eq!(pending["state"], "unknown");
        assert_eq!(pending["pending_txid"], "18446744073709551615");
        assert!(pending["applied_sps"].is_null() && pending["closed"].is_null());
        r.pending_txid = None;
        r.result = Ok(Rate {
            revision: 2,
            sps: 500,
        });
        r.progress = Progress::Completed;
        r.close = Some(Err(WireError::Stale));
        let done = encode_report(r);
        assert_eq!(done["state"], "verified");
        assert_eq!(done["closed"], false);
        assert_eq!(done["applied_revision"], 2);
        assert!(done["error"].is_null() && done["close_error"].is_string());
    }

    fn encode(port: &str, uid: DeviceUid, requested: u16, report: UsbRateReport) -> String {
        let state = match report.progress {
            Progress::Completed if report.result.is_ok() => "verified",
            Progress::NotSent => "not_sent",
            Progress::Rejected(_) => "rejected",
            _ => "unknown",
        };
        let applied = report.result.ok();
        serde_json::json!({
            "port":port, "uid":uid.to_string(), "requested_sps":requested, "state":state,
            "baseline_sps":report.baseline.map(|b| b.sps),
            "baseline_revision":report.baseline.map(|b| b.revision),
            "applied_sps":applied.map(|v| v.sps), "applied_revision":applied.map(|v| v.revision),
            "pending_txid":report.pending_txid.map(|id| id.to_string()),
            "closed":report.close.map(|v| v.is_ok()),
            "error":report.result.err().map(|e| e.to_string()),
            "close_error":report.close.and_then(Result::err).map(|e| e.to_string()),
        })
        .to_string()
    }
}

#[test]
fn strict_device_uid_preserves_wire_byte_order() {
    assert_eq!(
        uid_bytes("000102030405060708090a0b0c0d0e0F"),
        Some(std::array::from_fn(|i| i as u8))
    );
    for raw in [
        "",
        "00000000000000000000000000000000",
        "FFFFFFFFFFFFFFFFFFFFFFFFFFFFFFFF",
        " 00102030405060708090a0b0c0d0e0f",
        "Z00102030405060708090a0b0c0d0e0f",
    ] {
        assert!(uid_bytes(raw).is_none());
    }
}

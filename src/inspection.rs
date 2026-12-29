//! Explicit, read-only discovery. No acquisition worker is created.
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

#[pyfunction]
pub(crate) fn inspect_usb_json(
    py: Python<'_>,
    port: String,
    family: String,
    controlled_start: bool,
    features: Vec<u16>,
    timeout: f64,
) -> PyResult<String> {
    if !controlled_start
        || port.trim().is_empty()
        || features.len() > 128
        || !matches!(family.as_str(), "esp32" | "stm32" | "stm32-ad1")
    {
        return Err(PyValueError::new_err(
            "confirm the USB family, port and controlled startup",
        ));
    }
    let timeout = crate::duration(timeout)?;
    #[cfg(not(all(sdk_usb_inspection, any(feature = "eeg8", feature = "eeg32"))))]
    {
        let _ = (py, timeout);
        #[cfg(not(any(feature = "eeg8", feature = "eeg32")))]
        return Err(PyValueError::new_err(
            "USB family does not match the installed backend",
        ));
        #[cfg(any(feature = "eeg8", feature = "eeg32"))]
        Err(pyo3::exceptions::PyNotImplementedError::new_err(
            "the linked OmniBCI SDK does not provide read-only USB inspection",
        ))
    }
    #[cfg(all(sdk_usb_inspection, any(feature = "eeg8", feature = "eeg32")))]
    py.detach(move || inspect(&port, &family, &features, timeout))
}

#[cfg(all(sdk_usb_inspection, any(feature = "eeg8", feature = "eeg32")))]
fn inspect(
    port: &str,
    family: &str,
    features: &[u16],
    timeout: std::time::Duration,
) -> PyResult<String> {
    use crate::error::{DeviceTimeoutError, DisconnectedError, InvalidStateError, TransportError};
    use omnibci_sdk::discovery::{self, Cancellation, Link, UsbFamily, UsbInputBoundary};
    use omnibci_sdk::error::ErrorKind;
    let error = |e: omnibci_sdk::error::Error| match e.kind() {
        ErrorKind::Timeout => DeviceTimeoutError::new_err(e.to_string()),
        ErrorKind::InvalidState => InvalidStateError::new_err(e.to_string()),
        ErrorKind::Disconnected => DisconnectedError::new_err(e.to_string()),
        _ => TransportError::new_err(e.to_string()),
    };
    let start = std::time::Instant::now();
    let candidate = discovery::usb_candidates_typed()
        .map_err(error)?
        .into_iter()
        .find(|c| c.key == port && c.link == Link::Usb)
        .ok_or_else(|| DisconnectedError::new_err("selected USB data port not present"))?;
    let family = match family {
        #[cfg(feature = "eeg8")]
        "esp32" => UsbFamily::Esp32Serial,
        #[cfg(feature = "eeg32")]
        "stm32-ad1" => UsbFamily::Stm32Ad1Whitelist,
        #[cfg(feature = "eeg32")]
        "stm32" => UsbFamily::Stm32Legacy,
        _ => {
            return Err(PyValueError::new_err(
                "USB family does not match the installed backend",
            ));
        }
    };
    let view = discovery::inspect_selected_usb_typed(
        &candidate,
        family,
        UsbInputBoundary::ControlledStart,
        features,
        &Cancellation::default(),
        timeout.saturating_sub(start.elapsed()),
    )
    .map_err(error)?;
    let Some(snapshot) = view.snapshot else {
        return Ok(serde_json::json!({"port":port,"legacy_only":true}).to_string());
    };
    Ok(target_json(port, &snapshot.archive(), 0, features)?.to_string())
}

#[cfg(sdk_usb_inspection)]
pub(crate) fn target_json(
    port: &str,
    path: &omnibci_sdk::protocol::oddp::ArchivedPath,
    id: u8,
    features: &[u16],
) -> PyResult<serde_json::Value> {
    use crate::error::TransportError;
    use omnibci_sdk::protocol::oddp::{Support, feature};
    let target = path
        .evidence
        .targets
        .get(&id)
        .ok_or_else(|| TransportError::new_err("no reply for selected target"))?;
    let board = target.board;
    let mut results = Vec::new();
    for &id in features {
        let support = match target.capabilities.get(id) {
            Support::Supported => Some(true),
            Support::Unsupported => Some(false),
            Support::Unknown => None,
        };
        let detail = target.details.get(&id);
        let status = target.status.get(&id);
        results.push(serde_json::json!({
            "id": id, "supported":support,
            "schema":detail.map(|d| d.schema),
            "link_mask":detail.map(|d| d.link_mask),
            "requires_idle":detail.map(|d| d.idle_required),
            "parameters":detail.map(|d| &d.parameters),
            "available":status.and_then(|s| s.available),
            "enabled":status.and_then(|s| s.enabled),
            "reason":status.map(|s| s.reason),
        }));
    }
    let effective_rates = if features.contains(&feature::SAMPLE_RATE) {
        target
            .details
            .get(&feature::SAMPLE_RATE)
            .and_then(|details| target.transport.as_ref()?.effective_rates(details))
    } else {
        None
    };
    let assessments = if id == 0 {
        #[cfg(sdk_m5_tasks)]
        {
            let e = |v: omnibci_sdk::protocol::oddp::Eligibility| {
                serde_json::json!({
                    "board": format!("{:?}", v.board).to_ascii_lowercase(),
                    "path": format!("{:?}", v.path()).to_ascii_lowercase(),
                    "codec": v.codec,
                    "available": v.available,
                    "ready": v.ready(),
                })
            };
            let s = &path.evidence;
            Some(serde_json::json!({
                "bulk_config": e(s.assess_bulk_config(true, false)),
                "usb_impedance_scan": e(s.assess_usb_impedance(false, false, false)),
                "usb_impedance_continuous": e(s.assess_usb_impedance(true, false, false)),
                "native_impedance_scan": e(s.assess_native_impedance(false, false, false, false, false)),
                "native_impedance_continuous": e(s.assess_native_impedance(true, false, false, false, false)),
                "live_loff": e(s.assess_live_loff(false)),
                "trigger_events": e(s.assess_trigger_events(true, false)),
                "imu": e(s.assess_imu(true, false)),
                "sd_recording": e(s.assess_sd_recording(true, false)),
                "device_recording": e(s.assess_device_recording(false, true, false)),
                "stream_subscription": e(s.assess_device_recording(true, true, false)),
            }))
        }
        #[cfg(not(sdk_m5_tasks))]
        {
            None::<serde_json::Value>
        }
    } else {
        None
    };
    Ok(serde_json::json!({
        "port":port, "legacy_only":false, "target":id,
        "vendor_id":board.map(|b| b.vendor), "product_id":board.map(|b| b.product),
        "board_id":board.map(|b| b.board), "board_source":board.map(|b| b.board_source),
        "revision":board.and_then(|b| b.revision), "revision_source":board.map(|b| b.revision_source),
        "record_invalid":board.map(|b| b.record_invalid),
        "uid":target.identity.map(|i| i.uid.to_string()),
        "persistent":target.identity.is_some_and(|i| i.persistent),
        "generation":path.observed_generation.to_string(), "link":target.path.map(|p|p.link),
        "boot_id":target.path.map(|p|p.boot_id.to_string()), "path_id":target.path.map(|p|p.path_id),
        "features":results, "unavailable":target.unavailable,
        "complete": path.was_complete,
        "effective_rates": effective_rates,
        "assessments": assessments,
    }))
}

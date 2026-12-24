//! Explicit, read-only H563 radio inspection. Only the selected link may take a temporary lease.
#[cfg(sdk_radio_inspection)]
use crate::esb::Deadline;
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;

#[pyfunction]
pub(crate) fn inspect_radio_json(
    py: Python<'_>,
    transport: String,
    key: String,
    peer: Option<String>,
    features: Vec<u16>,
    timeout: f64,
) -> PyResult<String> {
    if key.trim().is_empty() || features.len() > 128 || features.contains(&0xffff) {
        return Err(PyValueError::new_err(
            "provide a non-empty radio key and at most 128 valid feature IDs",
        ));
    }
    let expected_peer = match transport.as_str() {
        "esb" => {
            let raw = peer.as_deref().ok_or_else(|| {
                PyValueError::new_err("ESB inspection requires an explicit 16-hex E73 peer")
            })?;
            Some(parse_peer(raw)?)
        }
        "ble" => peer.as_deref().map(parse_peer).transpose()?,
        _ => {
            return Err(PyValueError::new_err("transport must be 'esb' or 'ble'"));
        }
    };
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_radio_inspection))]
    {
        let _ = (py, expected_peer, timeout);
        Err(pyo3::exceptions::PyNotImplementedError::new_err(
            "the linked OmniBCI SDK does not provide read-only radio inspection",
        ))
    }
    #[cfg(sdk_radio_inspection)]
    py.detach(move || inspect(&transport, &key, expected_peer, &features, timeout))
}

fn parse_peer(raw: &str) -> PyResult<u64> {
    if raw.len() != 16 || !raw.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(PyValueError::new_err(
            "peer must be a 16-character hexadecimal E73 Radio UID",
        ));
    }
    let value = u64::from_str_radix(raw, 16).map_err(|_| {
        PyValueError::new_err("peer must be a 16-character hexadecimal E73 Radio UID")
    })?;
    if matches!(value, 0 | u64::MAX) {
        return Err(PyValueError::new_err("peer must not be all-zero or all-FF"));
    }
    Ok(value)
}

#[cfg(sdk_radio_inspection)]
fn map_sdk_error(error: omnibci_sdk::error::Error) -> PyErr {
    use crate::error::{
        BufferOverflowError, ConfigurationError, DeviceTimeoutError, DisconnectedError,
        InvalidStateError, TransportError,
    };
    use omnibci_sdk::error::ErrorKind;

    let message = error.to_string();
    match error.kind() {
        ErrorKind::Timeout | ErrorKind::Cancelled => DeviceTimeoutError::new_err(message),
        ErrorKind::InvalidState | ErrorKind::Busy => InvalidStateError::new_err(message),
        ErrorKind::InvalidConfiguration => ConfigurationError::new_err(message),
        ErrorKind::Disconnected => DisconnectedError::new_err(message),
        ErrorKind::Overflow => BufferOverflowError::new_err(message),
        _ => TransportError::new_err(message),
    }
}

#[cfg(sdk_radio_inspection)]
fn map_error_with_deadline(deadline: &Deadline, error: omnibci_sdk::error::Error) -> PyErr {
    if let Err(timeout) = deadline.remaining() {
        return crate::error::map_error(timeout);
    }
    map_sdk_error(error)
}

#[cfg(sdk_radio_inspection)]
fn choose_unique(
    candidates: Vec<omnibci_sdk::discovery::Candidate>,
    key: &str,
    link: omnibci_sdk::discovery::Link,
) -> PyResult<omnibci_sdk::discovery::Candidate> {
    use crate::error::{DisconnectedError, InvalidStateError};

    let mut matches = candidates
        .into_iter()
        .filter(|c| c.key == key && c.link == link);
    let selected = matches.next().ok_or_else(|| {
        DisconnectedError::new_err("selected endpoint missing or wrong transport")
    })?;
    if matches.next().is_some() {
        return Err(InvalidStateError::new_err("ambiguous endpoint candidate"));
    }
    Ok(selected)
}

#[cfg(sdk_radio_inspection)]
fn inspect(
    transport: &str,
    key: &str,
    expected_peer: Option<u64>,
    features: &[u16],
    timeout: std::time::Duration,
) -> PyResult<String> {
    use crate::error::TransportError;
    use omnibci_sdk::discovery::{self, Board, Link};
    use omnibci_sdk::protocol::oddp::Route;

    let deadline = Deadline::start(timeout).map_err(crate::error::map_error)?;
    match transport {
        "esb" => {
            let peer = expected_peer.ok_or_else(|| {
                PyValueError::new_err("ESB inspection requires an explicit 16-hex E73 peer")
            })?;
            deadline.remaining().map_err(crate::error::map_error)?;
            let candidates = discovery::usb_candidates_typed()
                .map_err(|e| map_error_with_deadline(&deadline, e))?;
            deadline.remaining().map_err(crate::error::map_error)?;
            let selected = choose_unique(candidates, key, Link::Esb)?;
            if !selected.is_esb_receiver() || selected.hint != Some(Board::Stm32) {
                return Err(TransportError::new_err(
                    "selected USB endpoint is not an H563 ESB receiver",
                ));
            }
            let remaining = deadline.remaining().map_err(crate::error::map_error)?;
            let link = discovery::radio::open_selected_esb_typed(
                &selected,
                peer,
                &deadline.cancel,
                remaining,
            )
            .map_err(|e| map_error_with_deadline(&deadline, e))?;
            inspect_selected_link(
                link,
                transport,
                key,
                Route::Esb,
                Some(peer),
                features,
                &deadline,
            )
        }
        "ble" => {
            deadline.remaining().map_err(crate::error::map_error)?;
            let candidates = discovery::ble_candidates_typed(&deadline.cancel)
                .map_err(|e| map_error_with_deadline(&deadline, e))?;
            deadline.remaining().map_err(crate::error::map_error)?;
            let selected = choose_unique(candidates, key, Link::Ble)?;
            if selected.hint.is_some_and(|h| h != Board::Stm32) {
                return Err(TransportError::new_err(
                    "selected BLE endpoint is not an H563 candidate",
                ));
            }
            let remaining = deadline.remaining().map_err(crate::error::map_error)?;
            let link =
                discovery::radio::open_e73_ble_typed(&selected, None, &deadline.cancel, remaining)
                    .map_err(|e| map_error_with_deadline(&deadline, e))?;
            inspect_selected_link(
                link,
                transport,
                key,
                Route::E73Ble,
                expected_peer,
                features,
                &deadline,
            )
        }
        _ => Err(PyValueError::new_err("transport must be 'esb' or 'ble'")),
    }
}

// An old peer can ignore GET_PROTOCOL for the entire discovery budget.
// Let the SDK classify that silence and close its lease before the request
// timer fires. Never turn a cancelled probe or a partial reply into a match.
#[cfg(sdk_radio_inspection)]
fn response_budget(remaining: std::time::Duration) -> std::time::Duration {
    remaining - (remaining / 4).min(std::time::Duration::from_millis(500))
}

#[cfg(sdk_radio_inspection)]
fn inspect_selected_link(
    mut link: impl omnibci_sdk::discovery::radio::SelectedRadio,
    transport: &str,
    key: &str,
    expected_route: omnibci_sdk::protocol::oddp::Route,
    expected_peer: Option<u64>,
    features: &[u16],
    deadline: &Deadline,
) -> PyResult<String> {
    use crate::error::{InvalidStateError, TransportError};
    use omnibci_sdk::discovery::radio::inspect_radio_endpoint_typed;

    let Some(binding) = link.binding() else {
        return Err(InvalidStateError::new_err("no verified E73 radio binding"));
    };
    if binding.route != expected_route {
        return Err(TransportError::new_err(
            "verified radio route does not match requested transport",
        ));
    }
    if expected_peer.is_some_and(|peer| peer != binding.e73_id) {
        return Err(TransportError::new_err(
            "verified E73 Radio UID does not match requested peer",
        ));
    }
    let remaining = deadline.remaining().map_err(crate::error::map_error)?;
    let result = inspect_radio_endpoint_typed(
        &mut link,
        binding.e73_id,
        features,
        &deadline.cancel,
        response_budget(remaining),
    );
    drop(link);
    let inspection = result.map_err(|e| map_error_with_deadline(deadline, e))?;
    deadline.remaining().map_err(crate::error::map_error)?;
    if inspection.endpoint != binding
        || inspection.snapshot.as_ref().is_some_and(|snapshot| {
            snapshot.generation != binding.generation || snapshot.route != binding.route
        })
    {
        return Err(InvalidStateError::new_err(
            "radio binding changed during inspection",
        ));
    }
    let peer = format!("{:016X}", inspection.endpoint.e73_id);
    let Some(snapshot) = inspection.snapshot else {
        return Ok(serde_json::json!({
            "transport": transport,
            "key": key,
            "peer": peer,
            "generation": inspection.endpoint.generation.to_string(),
            "complete": false,
            "targets": [],
        })
        .to_string());
    };
    let archived = snapshot.archive();
    let targets = archived
        .evidence
        .targets
        .keys()
        .map(|&id| crate::inspection::target_json(key, &archived, id, features))
        .collect::<PyResult<Vec<_>>>()?;
    Ok(serde_json::json!({
        "transport": transport,
        "key": key,
        "peer": peer,
        "generation": archived.observed_generation.to_string(),
        "complete": archived.was_complete,
        "targets": targets,
    })
    .to_string())
}

#[cfg(all(test, sdk_radio_inspection))]
#[test]
fn discovery_wait_preserves_the_request_deadline_and_cleanup_window() {
    use std::time::Duration as D;
    assert_eq!(response_budget(D::ZERO), D::ZERO);
    assert_eq!(response_budget(D::from_millis(80)), D::from_millis(60));
    assert_eq!(response_budget(D::from_secs(6)), D::from_millis(5500));
}

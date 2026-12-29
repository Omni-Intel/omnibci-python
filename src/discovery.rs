//! Enumeration and discovery entry points for the Python extension.
#[cfg(feature = "eeg32")]
use crate::esb;
use crate::{duration, error::map_error, session_types::Error};
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
use omnibci_sdk::session;
use pyo3::prelude::*;

#[pyfunction]
pub(crate) fn serial_ports(py: Python<'_>) -> PyResult<Vec<String>> {
    py.detach(omnibci_sdk::discovery::serial_ports)
        .map_err(crate::error::TransportError::new_err)
}

#[pyfunction]
pub(crate) fn discover_ble_json(
    py: Python<'_>,
    timeout: f64,
    device_type: &str,
) -> PyResult<String> {
    let timeout = duration(timeout)?;
    let devices = py
        .detach(|| match device_type {
            #[cfg(feature = "eeg8")]
            "eeg8" => session::discover_ble(timeout),
            #[cfg(feature = "eeg32")]
            "eeg32" => session::discover_stm32_ble(timeout),
            #[cfg(feature = "emg8")]
            "emg8" => crate::emg_sdk::discover_ble(timeout),
            _ => Err(Error::InvalidConfig(
                "device_type does not match the installed backend".into(),
            )),
        })
        .map_err(map_error)?;
    let entries = devices
        .into_iter()
        .map(|device| {
            serde_json::json!({
                "id": device.key,
                "name": device.name,
                "address": device.address,
                "rssi_dbm": device.rssi_dbm,
            })
        })
        .collect();
    Ok(serde_json::Value::Array(entries).to_string())
}

#[cfg(feature = "eeg32")]
#[pyfunction]
pub(crate) fn list_dongles_json(py: Python<'_>) -> PyResult<String> {
    py.detach(esb::list_dongles)
        .map(|devices| devices.to_string())
        .map_err(map_error)
}

#[cfg(feature = "eeg32")]
#[pyfunction]
pub(crate) fn discover_dongles_json(py: Python<'_>, timeout: f64) -> PyResult<String> {
    let timeout = duration(timeout)?;
    let dongles = py
        .detach(|| esb::discover_dongles(timeout))
        .map_err(map_error)?;
    Ok(dongles.to_string())
}

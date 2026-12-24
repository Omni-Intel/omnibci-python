//! Enumeration and discovery entry points for the Python extension.
use crate::{config::duration, error::map_error, esb};
use omnibci_sdk::session::{self, Error};
use pyo3::prelude::*;

#[pyfunction]
pub(crate) fn serial_ports(py: Python<'_>) -> PyResult<Vec<String>> {
    py.detach(session::serial_ports).map_err(map_error)
}

#[pyfunction]
#[pyo3(signature = (timeout, device_type="esp32"))]
pub(crate) fn discover_ble_json(
    py: Python<'_>,
    timeout: f64,
    device_type: &str,
) -> PyResult<String> {
    let timeout = duration(timeout)?;
    let devices = py
        .detach(|| match device_type {
            "esp32" => session::discover_ble(timeout),
            "stm32" => session::discover_stm32_ble(timeout),
            _ => Err(Error::InvalidConfig(
                "device_type must be esp32 or stm32".into(),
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

#[pyfunction]
pub(crate) fn list_dongles_json(py: Python<'_>) -> PyResult<String> {
    py.detach(esb::list_dongles)
        .map(|devices| devices.to_string())
        .map_err(map_error)
}

#[pyfunction]
pub(crate) fn discover_dongles_json(py: Python<'_>, timeout: f64) -> PyResult<String> {
    let timeout = duration(timeout)?;
    let dongles = py
        .detach(|| esb::discover_dongles(timeout))
        .map_err(map_error)?;
    Ok(dongles.to_string())
}

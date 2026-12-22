//! CPython registration for the OmniBCI SDK.
mod config;
mod decode;
mod device;
mod discovery;
mod error;
mod esb;
mod inspection;
mod radio_inspection;
mod rate_pilot;
mod samples;
mod trigger;

use device::NativeDevice;
use error::{
    BufferOverflowError, ConfigurationError, DeviceTimeoutError, DisconnectedError,
    InvalidStateError, OmniBCIError, TransportError,
};
use pyo3::prelude::*;

#[pymodule]
fn _native(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_class::<NativeDevice>()?;
    m.add_function(wrap_pyfunction!(decode::decode_triggers_json, m)?)?;
    m.add_class::<trigger::NativeTriggerController>()?;
    m.add_function(wrap_pyfunction!(discovery::serial_ports, m)?)?;
    m.add_function(wrap_pyfunction!(inspection::inspect_usb_json, m)?)?;
    m.add_function(wrap_pyfunction!(radio_inspection::inspect_radio_json, m)?)?;
    m.add_function(wrap_pyfunction!(rate_pilot::set_usb_rate_pilot_json, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::list_dongles_json, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::discover_ble_json, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::discover_dongles_json, m)?)?;
    m.add_function(wrap_pyfunction!(decode::decode_frames, m)?)?;
    m.add("SDK_VERSION", omnibci_sdk::SDK_VERSION)?;
    m.add("SDK_REVISION", "0ede14b9559d78280d17f4211cf113f480befd38")?;
    m.add("OmniBCIError", m.py().get_type::<OmniBCIError>())?;
    m.add(
        "DeviceTimeoutError",
        m.py().get_type::<DeviceTimeoutError>(),
    )?;
    m.add("InvalidStateError", m.py().get_type::<InvalidStateError>())?;
    m.add(
        "ConfigurationError",
        m.py().get_type::<ConfigurationError>(),
    )?;
    m.add("DisconnectedError", m.py().get_type::<DisconnectedError>())?;
    m.add(
        "BufferOverflowError",
        m.py().get_type::<BufferOverflowError>(),
    )?;
    m.add("TransportError", m.py().get_type::<TransportError>())?;
    Ok(())
}

//! CPython registration for the OmniBCI SDK.
mod config;
mod decode;
mod device;
mod discovery;
mod error;
mod esb;
mod inspection;
mod m5_tasks;
mod m6_maintenance;
mod radio_inspection;
mod rate_pilot;
mod samples;
mod stream_pilot;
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
    m.add_function(wrap_pyfunction!(stream_pilot::read_radio_rate_json, m)?)?;
    m.add_function(wrap_pyfunction!(stream_pilot::set_radio_rate_pilot_json, m)?)?;
    m.add_function(wrap_pyfunction!(
        stream_pilot::capture_usb_stream_pilot_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        stream_pilot::capture_radio_stream_pilot_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(m5_tasks::inspect_odmx_tcp_json, m)?)?;
    m.add_function(wrap_pyfunction!(m5_tasks::rk3506_record_cycle_json, m)?)?;
    m.add_function(wrap_pyfunction!(m5_tasks::decode_band_imu_status_json, m)?)?;
    m.add_function(wrap_pyfunction!(
        m5_tasks::decode_band_imu_packets_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        m6_maintenance::inspect_odmx_maintenance_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        m6_maintenance::export_odmx_log_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        m6_maintenance::list_odmx_records_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        m6_maintenance::export_odmx_record_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        m6_maintenance::check_odmp_manifest_file_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        m6_maintenance::evaluate_odmp_boot_report_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(discovery::list_dongles_json, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::discover_ble_json, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::discover_dongles_json, m)?)?;
    m.add_function(wrap_pyfunction!(decode::decode_frames, m)?)?;
    m.add("SDK_VERSION", omnibci_sdk::SDK_VERSION)?;
    m.add("SDK_REVISION", "7b25876a2e11ba11448c86572b859c846663219d")?;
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

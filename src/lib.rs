//! Shared PyO3 conversions and registration for individually built wheels.
#![cfg(any(feature = "eeg8", feature = "eeg32", feature = "trigger"))]

use pyo3::prelude::*;

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod config;
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod decode;
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod device;
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod discovery;
mod error;
#[cfg(feature = "eeg32")]
mod esb;
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod inspection;
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod m5_tasks;
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod m6_maintenance;
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod montage;
#[cfg(feature = "eeg32")]
mod radio_inspection;
#[cfg(feature = "eeg32")]
mod rate_pilot;
#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod samples;
#[cfg(feature = "eeg32")]
mod stream_pilot;
#[cfg(feature = "trigger")]
mod trigger;

pub(crate) fn duration(seconds: f64) -> PyResult<std::time::Duration> {
    if !seconds.is_finite() || seconds <= 0.0 || seconds > 60.0 {
        return Err(pyo3::exceptions::PyValueError::new_err(
            "timeout must be finite and within (0, 60] seconds",
        ));
    }
    Ok(std::time::Duration::from_secs_f64(seconds))
}

fn register_versions(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add("__version__", env!("CARGO_PKG_VERSION"))?;
    m.add("SDK_VERSION", omnibci_sdk::SDK_VERSION)?;
    m.add("SDK_REVISION", "4563496743f67b6c5a2bcf95dcc20f2b39147fe3")?;
    Ok(())
}

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
fn register_board(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_versions(m)?;
    m.add_class::<device::NativeDevice>()?;
    m.add_function(wrap_pyfunction!(discovery::serial_ports, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::discover_ble_json, m)?)?;
    m.add_function(wrap_pyfunction!(decode::decode_frames, m)?)?;
    m.add_function(wrap_pyfunction!(decode::decode_triggers_json, m)?)?;
    m.add_function(wrap_pyfunction!(inspection::inspect_usb_json, m)?)?;
    m.add_function(wrap_pyfunction!(m5_tasks::inspect_odmx_tcp_json, m)?)?;
    m.add_function(wrap_pyfunction!(m5_tasks::rk3506_record_cycle_json, m)?)?;
    m.add_function(wrap_pyfunction!(m5_tasks::decode_band_imu_status_json, m)?)?;
    m.add_function(wrap_pyfunction!(m5_tasks::decode_band_imu_packets_json, m)?)?;
    m.add_function(wrap_pyfunction!(
        m6_maintenance::inspect_odmx_maintenance_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(m6_maintenance::export_odmx_log_json, m)?)?;
    m.add_function(wrap_pyfunction!(m6_maintenance::list_odmx_records_json, m)?)?;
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
    m.add_function(wrap_pyfunction!(montage::list_montages_json, m)?)?;
    m.add_function(wrap_pyfunction!(montage::get_montage_json, m)?)?;
    m.add_function(wrap_pyfunction!(montage::parse_montage_toml_json, m)?)?;
    m.add_function(wrap_pyfunction!(montage::resolve_montage_json, m)?)?;
    m.add_function(wrap_pyfunction!(montage::montage_channel_index, m)?)?;
    Ok(())
}

#[cfg(feature = "eeg8")]
pub fn register_eeg8(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_board(m)
}

#[cfg(feature = "eeg32")]
pub fn register_eeg32(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_board(m)?;
    m.add_function(wrap_pyfunction!(discovery::list_dongles_json, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::discover_dongles_json, m)?)?;
    m.add_function(wrap_pyfunction!(radio_inspection::inspect_radio_json, m)?)?;
    m.add_function(wrap_pyfunction!(rate_pilot::set_usb_rate_pilot_json, m)?)?;
    m.add_function(wrap_pyfunction!(stream_pilot::read_radio_rate_json, m)?)?;
    m.add_function(wrap_pyfunction!(
        stream_pilot::set_radio_rate_pilot_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        stream_pilot::capture_usb_stream_pilot_json,
        m
    )?)?;
    m.add_function(wrap_pyfunction!(
        stream_pilot::capture_radio_stream_pilot_json,
        m
    )?)?;
    Ok(())
}

#[cfg(feature = "trigger")]
pub fn register_trigger(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_versions(m)?;
    m.add("DEFAULT_BAUD_RATE", omnibci_sdk::trigger::DEFAULT_BAUD_RATE)?;
    m.add(
        "ESP32_8CH_BAUD_RATE",
        omnibci_sdk::trigger::ESP32_8CH_BAUD_RATE,
    )?;
    m.add_class::<trigger::NativeTriggerController>()
}

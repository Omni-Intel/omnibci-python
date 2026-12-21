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
mod samples;
#[cfg(feature = "trigger")]
mod trigger;

fn duration(seconds: f64) -> PyResult<std::time::Duration> {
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
    m.add("SDK_REVISION", "70719fe17e42dbe3171bb5acb82ff28a0ff34f85")?;
    Ok(())
}

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
fn register_board(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_versions(m)?;
    m.add_class::<device::NativeDevice>()?;
    m.add_function(wrap_pyfunction!(discovery::serial_ports, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::discover_ble_json, m)?)?;
    m.add_function(wrap_pyfunction!(decode::decode_frames, m)?)?;
    Ok(())
}

#[cfg(feature = "eeg8")]
pub fn register_eeg8(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_board(m)
}

#[cfg(feature = "eeg32")]
pub fn register_eeg32(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_board(m)?;
    m.add_function(wrap_pyfunction!(decode::decode_triggers_json, m)?)?;
    m.add_function(wrap_pyfunction!(discovery::discover_dongles_json, m)?)?;
    Ok(())
}

#[cfg(feature = "trigger")]
pub fn register_trigger(m: &Bound<'_, PyModule>) -> PyResult<()> {
    register_versions(m)?;
    m.add_class::<trigger::NativeTriggerController>()
}

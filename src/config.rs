//! Validate Python configuration payloads before passing them to the SDK.
use omnibci_sdk::{protocol::FrontendConfig, session::Error};
use pyo3::{exceptions::PyValueError, prelude::*, types::PyInt};
use serde::Deserialize;
use std::time::Duration;

pub(crate) fn duration(seconds: f64) -> PyResult<Duration> {
    if !seconds.is_finite() || seconds <= 0.0 || seconds > 60.0 {
        return Err(PyValueError::new_err(
            "timeout must be finite and within (0, 60] seconds",
        ));
    }
    Ok(Duration::from_secs_f64(seconds))
}

pub(crate) fn esp32_mask(mask: &Bound<'_, PyAny>) -> PyResult<u8> {
    let invalid = || PyValueError::new_err("mask must be an integer in [0, 255]");
    if !mask.is_exact_instance_of::<PyInt>() {
        return Err(invalid());
    }
    mask.extract::<u8>().map_err(|_| invalid())
}

fn component_json(firmware: omnibci_sdk::transport::ComponentFirmware) -> serde_json::Value {
    serde_json::json!({
        "version": firmware.version,
        "revision": firmware.revision,
        "dirty": firmware.dirty,
        "state": firmware.state,
        "protocol": firmware.protocol,
    })
}

pub(crate) fn metadata_json(metadata: omnibci_sdk::transport::DeviceMetadata) -> serde_json::Value {
    serde_json::json!({
        "firmware": metadata.firmware,
        "hardware": metadata.hardware,
        "protocol": metadata.protocol,
        "stm32": metadata.stm32.map(component_json),
        "e73": metadata.e73.map(component_json),
    })
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Config {
    reference: u8,
    mode: u8,
    enabled_mask: u8,
    bias_mask: u8,
    srb2_mask: u8,
    gains: [u8; 8],
    #[serde(default = "default_sample_rate_hz")]
    sample_rate_hz: u16,
}

impl From<Config> for FrontendConfig {
    fn from(c: Config) -> Self {
        Self {
            reference: c.reference,
            mode: c.mode,
            enabled_mask: c.enabled_mask,
            bias_mask: c.bias_mask,
            srb2_mask: c.srb2_mask,
            gains: c.gains,
            verified: false,
        }
    }
}

fn default_sample_rate_hz() -> u16 {
    250
}

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct Stm32Config {
    mode: u8,
    #[serde(default = "default_sample_rate_hz")]
    sample_rate_hz: u16,
    enabled_mask: u32,
    bias_mask: u32,
    loff_mask: u32,
    gains: [u8; 32],
}

impl From<Stm32Config> for omnibci_sdk::stm32::Configuration {
    fn from(c: Stm32Config) -> Self {
        Self {
            mode: c.mode,
            sample_rate_hz: c.sample_rate_hz,
            enabled: c.enabled_mask,
            bias: c.bias_mask,
            loff: c.loff_mask,
            gains: c.gains,
        }
    }
}

pub(crate) fn esp32_config(json: &str) -> Result<(FrontendConfig, usize), Error> {
    let c: Config = serde_json::from_str(json).map_err(|e| Error::InvalidConfig(e.to_string()))?;
    let rate = usize::from(c.sample_rate_hz);
    let config = FrontendConfig::from(c);
    omnibci_sdk::device_control::frontend::validate_config(&config)
        .map_err(|e| Error::InvalidConfig(e.to_string()))?;
    Ok((config, rate))
}

pub(crate) fn stm32_config(json: &str) -> Result<omnibci_sdk::stm32::Configuration, Error> {
    serde_json::from_str::<Stm32Config>(json)
        .map(Into::into)
        .map_err(|e| Error::InvalidConfig(e.to_string()))
}

#[cfg(test)]
mod tests;

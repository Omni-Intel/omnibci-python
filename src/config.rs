//! Validate Python configuration payloads before passing them to the SDK.
use crate::session_types::Error;
#[cfg(feature = "eeg8")]
use omnibci_sdk::protocol::FrontendConfig;
#[cfg(feature = "eeg8")]
use pyo3::{exceptions::PyValueError, prelude::*, types::PyInt};
use serde::Deserialize;

#[cfg(feature = "eeg8")]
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

#[cfg(feature = "eeg8")]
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

#[cfg(feature = "eeg8")]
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

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
fn default_sample_rate_hz() -> u16 {
    250
}

#[cfg(feature = "eeg32")]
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

#[cfg(feature = "eeg32")]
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

#[cfg(feature = "eeg8")]
pub(crate) fn esp32_config(json: &str) -> Result<(FrontendConfig, usize), Error> {
    let c: Config = serde_json::from_str(json).map_err(|e| Error::InvalidConfig(e.to_string()))?;
    let rate = usize::from(c.sample_rate_hz);
    let config = FrontendConfig::from(c);
    omnibci_sdk::device_control::frontend::validate_config(&config)
        .map_err(|e| Error::InvalidConfig(e.to_string()))?;
    Ok((config, rate))
}

#[cfg(feature = "eeg32")]
pub(crate) fn stm32_config(json: &str) -> Result<omnibci_sdk::stm32::Configuration, Error> {
    serde_json::from_str::<Stm32Config>(json)
        .map(Into::into)
        .map_err(|e| Error::InvalidConfig(e.to_string()))
}

#[cfg(feature = "emg8")]
#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct EmgConfigWire {
    mode: u8,
    enabled_mask: u8,
    rld_enabled: bool,
    gains: [u8; 8],
    #[serde(default = "default_emg_sample_rate_hz")]
    sample_rate_hz: u16,
}

#[cfg(feature = "emg8")]
fn default_emg_sample_rate_hz() -> u16 {
    1000
}

#[cfg(feature = "emg8")]
pub(crate) fn emg_config(json: &str) -> Result<crate::emg_sdk::frontend::Settings, Error> {
    use crate::emg_sdk::frontend::{FIXED_GAIN, InputMode, Settings};
    let c: EmgConfigWire =
        serde_json::from_str(json).map_err(|e| Error::InvalidConfig(e.to_string()))?;
    if !matches!(c.sample_rate_hz, 250 | 500 | 1000 | 2000) {
        return Err(Error::InvalidConfig(
            "EMG sample_rate_hz must be 250, 500, 1000, or 2000".into(),
        ));
    }
    if c.gains != [FIXED_GAIN; 8] {
        return Err(Error::InvalidConfig(
            "CH585F ADS1298 uses a fixed gain of 6 on all 8 channels".into(),
        ));
    }
    let mode = InputMode::try_from(c.mode).map_err(|e| Error::InvalidConfig(e.to_string()))?;
    Settings::new(mode, c.enabled_mask, c.rld_enabled)
        .map_err(|e| Error::InvalidConfig(e.to_string()))
}

#[cfg(test)]
mod tests;

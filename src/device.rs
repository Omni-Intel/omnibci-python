//! Python ownership and GIL boundaries for managed SDK sessions.
use crate::{
    config::metadata_json,
    duration,
    error::{ConfigurationError, map_error, map_montage_error},
    montage::{parse_selection_json, parse_signal_kind},
    samples::pack_samples,
};
#[cfg(feature = "eeg32")]
use crate::{config::stm32_config, esb, samples::triggers_json};
#[cfg(feature = "eeg8")]
use crate::{
    config::{esp32_config, esp32_mask},
    samples::trigger_batches_json,
};
use omnibci_sdk::montage::{MontageError, MontageSelection, ResolvedMontage, SignalKind};
#[cfg(feature = "eeg8")]
use omnibci_sdk::session::Device;
#[cfg(feature = "eeg32")]
use omnibci_sdk::session::Stm32Device;
use omnibci_sdk::session::{Error, Samples};
use pyo3::{exceptions::PyValueError, prelude::*, types::PyDict};
use std::{
    sync::{Arc, Mutex},
    time::Duration,
};

#[cfg(feature = "eeg8")]
use std::time::Instant;

enum Backend {
    #[cfg(feature = "eeg8")]
    Esp32(Device),
    #[cfg(feature = "eeg32")]
    Stm32(Stm32Device),
}

impl Backend {
    fn width(&self) -> usize {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(_) => 8,
            #[cfg(feature = "eeg32")]
            Self::Stm32(_) => 32,
        }
    }
    fn start(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.start(timeout),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.start(timeout),
        }
    }
    fn stop(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.stop(timeout),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.stop(timeout),
        }
    }
    fn close(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.close(timeout),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.close(timeout),
        }
    }
    fn read(&mut self, timeout: Duration) -> Result<(Samples, Arc<ResolvedMontage>), Error> {
        match self {
            // Board serializes the complete measurement transaction. Keep its
            // existing read path while consuming the SDK's isolated LOFF queue.
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => match d.snapshot().measurement {
                omnibci_sdk::session::MeasurementState::Idle => {
                    let ms = d.read_with_montage(timeout)?;
                    Ok((ms.samples, ms.montage))
                }
                _ => Ok((d.read_impedance(timeout)?, d.montage())),
            },
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => {
                let ms = d.read_with_montage(timeout)?;
                Ok((ms.samples, ms.montage))
            }
        }
    }
    fn available_montages_json(&self) -> Result<String, serde_json::Error> {
        let summaries = match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.available_montages(),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.available_montages(),
        };
        serde_json::to_string(&summaries)
    }
    fn montage_json(&self) -> Result<String, serde_json::Error> {
        let resolved = match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.montage(),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.montage(),
        };
        serde_json::to_string(resolved.as_ref())
    }
    fn set_montage(
        &mut self,
        selection: MontageSelection,
    ) -> Result<Arc<ResolvedMontage>, MontageError> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.set_montage(selection),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.set_montage(selection),
        }
    }
    fn channel_index(&self, name: &str) -> Result<usize, MontageError> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.channel_index(name),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.channel_index(name),
        }
    }
    fn channel_index_by_physical(&self, physical_channel: usize) -> Result<usize, MontageError> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.montage().channel_index_by_physical(physical_channel),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.montage().channel_index_by_physical(physical_channel),
        }
    }
    fn indices_by_kind(&self, kind: SignalKind) -> Vec<usize> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.indices_by_kind(kind),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.indices_by_kind(kind),
        }
    }
    fn configure(&mut self, json: &str, timeout: Duration) -> Result<(), Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => {
                let (config, rate) = esp32_config(json)?;
                let started = Instant::now();
                if rate != d.snapshot().sample_rate_hz {
                    d.set_sample_rate(rate, timeout)?;
                }
                d.configure(
                    config,
                    timeout
                        .checked_sub(started.elapsed())
                        .ok_or(Error::Timeout)?,
                )
            }
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.configure(stm32_config(json)?, timeout),
        }
    }
    fn capabilities_json(&self) -> String {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => {
                let caps = d.capabilities();
                let board = format!("{:?}", caps.board).to_lowercase();
                serde_json::json!({
                    "board": board,
                    "board_id": caps.board_id,
                    "uid": caps.uid,
                    "protocol_mode": caps.protocol_mode,
                    "writable": caps.writable,
                    "channels": caps.channels,
                    "sample_rates": caps.sample_rates,
                    "gains": caps.gains,
                    "per_channel_gain": caps.per_channel_gain,
                    "srb2_supported": caps.srb2_supported,
                    "input_modes": caps.input_modes,
                    "bias_modes": caps.bias_modes,
                    "live_loff": caps.live_loff,
                    "impedance": caps.impedance,
                    "trigger_input": caps.trigger_input,
                    "trigger_usb": caps.trigger_usb,
                    "trigger_ble": caps.trigger_ble,
                    "ble_codecs": caps.ble_codecs,
                    "ble_format_eeg": caps.ble_format(false),
                    "ble_format_triggers": caps.ble_format(true),
                })
                .to_string()
            }
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => match d.capabilities() {
                None => "null".to_string(),
                Some(c) => {
                    let route = match c.route {
                        omnibci_sdk::protocol::oddp::Route::Usb => "usb",
                        omnibci_sdk::protocol::oddp::Route::E73Ble
                        | omnibci_sdk::protocol::oddp::Route::IntegratedBle => "ble",
                        omnibci_sdk::protocol::oddp::Route::Esb => "esb",
                        _ => "other",
                    };
                    serde_json::json!({
                        "route": route,
                        "table_revisions": c.table_revisions,
                        "sample_rates": c.sample_rates,
                        "impedance_scan": c.impedance_scan,
                        "impedance_continuous": c.impedance_continuous,
                        "live_loff": c.live_loff,
                        "battery_voltage": c.battery_voltage,
                        "sd_status": c.sd_status,
                        "sd_control": c.sd_control,
                    })
                    .to_string()
                }
            },
        }
    }
    fn status_json(&self) -> String {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => serde_json::json!(d.get_status()).to_string(),
            #[cfg(feature = "eeg32")]
            Self::Stm32(_) => "null".to_string(),
        }
    }
    fn enable_triggers(&mut self, enabled: bool) -> Result<(), Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.enable_trigger_events(enabled),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => {
                if !enabled {
                    return Err(Error::InvalidConfig(
                        "EEG-32 hardware trigger events are always enabled".into(),
                    ));
                }
                if d.snapshot().state != omnibci_sdk::session::State::Ready {
                    return Err(Error::InvalidState);
                }
                Ok(())
            }
        }
    }
    fn snapshot_json(&self) -> String {
        match self {
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => {
                let s = d.snapshot();
                let config = s.config.map(|c| {
                    serde_json::json!({
                        "mode": c.mode,
                        "sample_rate_hz": c.sample_rate_hz,
                        "enabled_mask": c.enabled,
                        "bias_mask": c.bias,
                        "loff_mask": c.loff,
                        "gains": c.gains.as_slice(),
                        "verified": true,
                    })
                });
                let metadata = s.metadata.map(metadata_json);
                serde_json::json!({
                    "state": format!("{:?}", s.state).to_lowercase(),
                    "config": config,
                    "metadata": metadata,
                    "generation": s.generation,
                    "samples": s.samples,
                    "missing_samples": s.missing_samples,
                    "crc_errors": s.crc_errors,
                    "ble": {},
                    "error": s.error.map(|e| e.to_string()),
                })
                .to_string()
            }
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => {
                let s = d.snapshot();
                let config = s.config.map(|c| {
                    serde_json::json!({
                        "sample_rate_hz": s.sample_rate_hz,
                        "reference": c.reference,
                        "mode": c.mode,
                        "enabled_mask": c.enabled_mask,
                        "bias_mask": c.bias_mask,
                        "srb2_mask": c.srb2_mask,
                        "gains": c.gains,
                        "verified": c.verified,
                    })
                });
                let metadata = s.metadata.map(metadata_json);
                serde_json::json!({
                    "state": format!("{:?}", s.state).to_lowercase(),
                    "config": config,
                    "metadata": metadata,
                    "generation": s.generation,
                    "samples": s.samples,
                    "missing_samples": s.missing_samples,
                    "crc_errors": s.crc_errors,
                    "ble": s.ble,
                    "error": s.error.map(|e| e.to_string()),
                })
                .to_string()
            }
        }
    }
}

#[cfg(feature = "eeg8")]
type Esp32ImpedanceScan = (Vec<Option<f64>>, u32, u32, u32);
#[pyclass(frozen, module = "omnibci._native")]
pub(crate) struct NativeDevice {
    device: Mutex<Option<Backend>>,
}

impl NativeDevice {
    fn with<T: Send>(
        &self,
        py: Python<'_>,
        operation: impl FnOnce(&mut Backend) -> Result<T, Error> + Send,
    ) -> PyResult<T> {
        py.detach(|| {
            let mut guard = self.device.lock().map_err(|_| Error::WorkerPanicked)?;
            let device = guard.as_mut().ok_or(Error::Disconnected)?;
            operation(device)
        })
        .map_err(map_error)
    }
}

#[pymethods]
impl NativeDevice {
    #[staticmethod]
    fn connect(py: Python<'_>, endpoint: &str, timeout: f64, device_type: &str) -> PyResult<Self> {
        let timeout = duration(timeout)?;
        let (kind, address) = endpoint.split_once("://").ok_or_else(|| {
            PyValueError::new_err(
                "endpoint must be serial://PORT, ble://KEY, or esb://PORT[?board=ID]",
            )
        })?;
        if address.is_empty() || !matches!(kind, "serial" | "ble" | "esb") {
            return Err(PyValueError::new_err(
                "endpoint must be serial://PORT, ble://KEY, or esb://PORT[?board=ID]",
            ));
        }
        let device = py
            .detach(|| match device_type {
                #[cfg(feature = "eeg8")]
                "eeg8" => match kind {
                    "serial" => Device::connect_serial(address, timeout),
                    "ble" => Device::connect_ble(address, timeout),
                    _ => Err(Error::InvalidConfig(
                        "esb:// endpoints require device_type='eeg32'".into(),
                    )),
                }
                .map(Backend::Esp32),
                #[cfg(feature = "eeg32")]
                "eeg32" => match kind {
                    "esb" => esb::connect(address, timeout),
                    _ => Stm32Device::connect(kind, address, timeout),
                }
                .map(Backend::Stm32),
                _ => Err(Error::InvalidConfig(
                    "device_type does not match the installed backend".into(),
                )),
            })
            .map_err(map_error)?;
        Ok(Self {
            device: Mutex::new(Some(device)),
        })
    }
    fn start(&self, py: Python<'_>, timeout: f64) -> PyResult<()> {
        let timeout = duration(timeout)?;
        self.with(py, |d| d.start(timeout))
    }
    fn stop(&self, py: Python<'_>, timeout: f64) -> PyResult<()> {
        let timeout = duration(timeout)?;
        self.with(py, |d| d.stop(timeout))
    }
    fn close(&self, py: Python<'_>, timeout: f64) -> PyResult<()> {
        let timeout = duration(timeout)?;
        self.with(py, |d| d.close(timeout))
    }
    fn configure(&self, py: Python<'_>, config_json: &str, timeout: f64) -> PyResult<()> {
        let timeout = duration(timeout)?;
        self.with(py, |d| d.configure(config_json, timeout))
    }
    #[cfg(feature = "eeg8")]
    /// Enable or disable LOFF; success requires a fresh SDK readback confirmation.
    fn set_lead_off(&self, py: Python<'_>, mask: &Bound<'_, PyAny>, timeout: f64) -> PyResult<()> {
        let mask = esp32_mask(mask)?;
        let timeout = duration(timeout)?;
        self.with(py, |d| match d {
            #[cfg(feature = "eeg8")]
            Backend::Esp32(device) => device.set_lead_off(mask, timeout),
            #[cfg(feature = "eeg32")]
            Backend::Stm32(_) => Err(Error::InvalidConfig(
                "use STM32 configuration for LOFF".into(),
            )),
        })
    }
    #[cfg(feature = "eeg8")]
    /// Run one firmware-owned ESP32 impedance scan; returns None to fall back to host A9.
    fn scan_impedance_esp32(
        &self,
        py: Python<'_>,
        mask: &Bound<'_, PyAny>,
        series_kohm: f64,
        timeout: f64,
    ) -> PyResult<Option<Esp32ImpedanceScan>> {
        let mask = esp32_mask(mask)?;
        let timeout = duration(timeout)?;
        self.with(py, |d| match d {
            #[cfg(feature = "eeg8")]
            Backend::Esp32(device) => Ok(device
                .scan_impedance_esp32(mask, series_kohm, timeout)?
                .map(|scan| {
                    (
                        scan.values_kohm[..omnibci_sdk::ADS_CHANNELS].to_vec(),
                        scan.open_mask,
                        scan.clipped_mask,
                        scan.unmeasured_mask,
                    )
                })),
            #[cfg(feature = "eeg32")]
            Backend::Stm32(_) => Err(Error::InvalidConfig(
                "ESP32 firmware impedance scan requires an ESP32 board".into(),
            )),
        })
    }
    fn capabilities_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| Ok(d.capabilities_json()))
    }
    fn status_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| Ok(d.status_json()))
    }
    fn enable_triggers(&self, py: Python<'_>, enabled: bool) -> PyResult<()> {
        self.with(py, |d| d.enable_triggers(enabled))
    }
    fn snapshot_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| Ok(d.snapshot_json()))
    }
    fn read_triggers_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| match d {
            #[cfg(feature = "eeg32")]
            Backend::Stm32(device) => {
                let (generation, events) = device.read_triggers()?;
                Ok(triggers_json(generation, &events).to_string())
            }
            #[cfg(feature = "eeg8")]
            Backend::Esp32(device) => {
                let mut collected = Vec::new();
                loop {
                    match device.read_trigger_events(Duration::ZERO) {
                        Ok(batch) => {
                            let batch_gen = batch.generation;
                            for event in batch.events {
                                collected.push((batch_gen, event));
                            }
                        }
                        Err(Error::Timeout) => break,
                        Err(e) => {
                            if !collected.is_empty() {
                                break;
                            }
                            return Err(e);
                        }
                    }
                }
                Ok(trigger_batches_json(device.snapshot().generation, &collected).to_string())
            }
        })
    }
    fn read<'py>(&self, py: Python<'py>, timeout: f64) -> PyResult<Bound<'py, PyDict>> {
        let timeout = duration(timeout)?;
        let ((samples, montage), width) = self.with(py, |d| Ok((d.read(timeout)?, d.width())))?;
        pack_samples(py, samples, width, Some(montage.as_ref()))
    }
    fn available_montages_json(&self, py: Python<'_>) -> PyResult<String> {
        let result = self.with(py, |d| Ok(d.available_montages_json()))?;
        result.map_err(|err| ConfigurationError::new_err(err.to_string()))
    }
    fn montage_json(&self, py: Python<'_>) -> PyResult<String> {
        let result = self.with(py, |d| Ok(d.montage_json()))?;
        result.map_err(|err| ConfigurationError::new_err(err.to_string()))
    }
    fn set_montage_json(&self, py: Python<'_>, selection_json: &str) -> PyResult<String> {
        let selection = parse_selection_json(selection_json)?;
        let resolved = self
            .with(py, |d| Ok(d.set_montage(selection)))?
            .map_err(map_montage_error)?;
        serde_json::to_string(resolved.as_ref())
            .map_err(|err| ConfigurationError::new_err(err.to_string()))
    }
    fn channel_index(&self, py: Python<'_>, name: &str) -> PyResult<usize> {
        self.with(py, |d| Ok(d.channel_index(name)))?
            .map_err(map_montage_error)
    }
    fn channel_index_by_physical(
        &self,
        py: Python<'_>,
        physical_channel: usize,
    ) -> PyResult<usize> {
        self.with(py, |d| Ok(d.channel_index_by_physical(physical_channel)))?
            .map_err(map_montage_error)
    }
    fn indices_by_kind(&self, py: Python<'_>, kind: &str) -> PyResult<Vec<usize>> {
        let kind = parse_signal_kind(kind)?;
        self.with(py, |d| Ok(d.indices_by_kind(kind)))
    }
}

impl Drop for NativeDevice {
    fn drop(&mut self) {
        // Forgotten explicit close must not hold Python's GIL during SDK shutdown.
        if let Ok(guard) = self.device.get_mut()
            && let Some(device) = guard.take()
        {
            let _ = std::thread::Builder::new()
                .name("omnibci-python-close".into())
                .spawn(move || drop(device));
        }
    }
}

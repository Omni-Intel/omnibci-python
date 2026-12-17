//! Python ownership and GIL boundaries for managed SDK sessions.
use crate::{
    config::{duration, esp32_config, esp32_mask, metadata_json, stm32_config},
    error::map_error,
    esb,
    samples::{pack_samples, triggers_json},
};
use omnibci_sdk::session::{Device, Error, Samples, Stm32Device};
use pyo3::{exceptions::PyValueError, prelude::*, types::PyDict};
use std::{
    sync::Mutex,
    time::{Duration, Instant},
};

enum Backend {
    Esp32(Device),
    Stm32(Stm32Device),
}

impl Backend {
    fn width(&self) -> usize {
        match self {
            Self::Esp32(_) => 8,
            Self::Stm32(_) => 32,
        }
    }
    fn start(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            Self::Esp32(d) => d.start(timeout),
            Self::Stm32(d) => d.start(timeout),
        }
    }
    fn stop(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            Self::Esp32(d) => d.stop(timeout),
            Self::Stm32(d) => d.stop(timeout),
        }
    }
    fn close(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            Self::Esp32(d) => d.close(timeout),
            Self::Stm32(d) => d.close(timeout),
        }
    }
    fn read(&mut self, timeout: Duration) -> Result<Samples, Error> {
        match self {
            // Board serializes the complete measurement transaction. Keep its
            // existing read path while consuming the SDK's isolated LOFF queue.
            Self::Esp32(d) => match d.snapshot().measurement {
                omnibci_sdk::session::MeasurementState::Idle => d.read(timeout),
                _ => d.read_impedance(timeout),
            },
            Self::Stm32(d) => d.read(timeout),
        }
    }
    fn configure(&mut self, json: &str, timeout: Duration) -> Result<(), Error> {
        match self {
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
            Self::Stm32(d) => d.configure(stm32_config(json)?, timeout),
        }
    }
    fn snapshot_json(&self) -> String {
        match self {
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

type Esp32ImpedanceScan = (Vec<Option<f64>>, u32, u32);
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
    #[pyo3(signature = (endpoint, timeout, device_type="esp32"))]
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
                "esp32" => match kind {
                    "serial" => Device::connect_serial(address, timeout),
                    "ble" => Device::connect_ble(address, timeout),
                    _ => Err(Error::InvalidConfig(
                        "esb:// endpoints require device_type='stm32'".into(),
                    )),
                }
                .map(Backend::Esp32),
                "stm32" => match kind {
                    "esb" => esb::connect(address, timeout),
                    _ => Stm32Device::connect(kind, address, timeout),
                }
                .map(Backend::Stm32),
                _ => Err(Error::InvalidConfig(
                    "device_type must be esp32 or stm32".into(),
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
    /// Enable or disable LOFF; success requires a fresh SDK readback confirmation.
    fn set_lead_off(&self, py: Python<'_>, mask: &Bound<'_, PyAny>, timeout: f64) -> PyResult<()> {
        let mask = esp32_mask(mask)?;
        let timeout = duration(timeout)?;
        self.with(py, |d| match d {
            Backend::Esp32(device) => device.set_lead_off(mask, timeout),
            Backend::Stm32(_) => Err(Error::InvalidConfig(
                "use STM32 configuration for LOFF".into(),
            )),
        })
    }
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
            Backend::Esp32(device) => Ok(device
                .scan_impedance_esp32(mask, series_kohm, timeout)?
                .map(|scan| {
                    (
                        scan.values_kohm[..omnibci_sdk::ADS_CHANNELS].to_vec(),
                        scan.open_mask | scan.unmeasured_mask,
                        scan.clipped_mask,
                    )
                })),
            Backend::Stm32(_) => Err(Error::InvalidConfig(
                "ESP32 firmware impedance scan requires an ESP32 board".into(),
            )),
        })
    }
    fn snapshot_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| Ok(d.snapshot_json()))
    }
    fn read_triggers_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| match d {
            Backend::Stm32(device) => {
                let (generation, events) = device.read_triggers()?;
                Ok(triggers_json(generation, &events).to_string())
            }
            Backend::Esp32(_) => Err(Error::InvalidConfig(
                "hardware trigger polling currently requires STM32".into(),
            )),
        })
    }
    fn read<'py>(&self, py: Python<'py>, timeout: f64) -> PyResult<Bound<'py, PyDict>> {
        let timeout = duration(timeout)?;
        let (samples, width) = self.with(py, |d| Ok((d.read(timeout)?, d.width())))?;
        pack_samples(py, samples, width)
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

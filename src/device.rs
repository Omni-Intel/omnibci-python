//! Python ownership and GIL boundaries for managed SDK sessions.
#[cfg(feature = "eeg8")]
use crate::config::{esp32_config, esp32_mask};
#[cfg(feature = "emg8")]
use crate::{
    config::emg_config,
    emg::{battery_view_json, imu_view_json, parse_emg_serial_address},
    emg_sdk::EmgCh585Device,
};
use crate::{
    config::metadata_json,
    duration,
    error::map_error,
    samples::pack_samples,
    session_types::{Error, Samples},
};
#[cfg(feature = "eeg32")]
use crate::{config::stm32_config, esb, samples::triggers_json};
#[cfg(feature = "eeg8")]
use omnibci_sdk::session::Device;
#[cfg(feature = "eeg32")]
use omnibci_sdk::session::Stm32Device;
use pyo3::{exceptions::PyValueError, prelude::*, types::PyDict};
use std::{sync::Mutex, time::Duration};

#[cfg(feature = "eeg8")]
use std::time::Instant;

enum Backend {
    #[cfg(feature = "eeg8")]
    Esp32(Device),
    #[cfg(feature = "eeg32")]
    Stm32(Stm32Device),
    #[cfg(feature = "emg8")]
    Emg(EmgCh585Device),
}

impl Backend {
    fn shape(&self) -> (usize, usize) {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(_) => (8, 3),
            #[cfg(feature = "eeg32")]
            Self::Stm32(_) => (32, 12),
            #[cfg(feature = "emg8")]
            Self::Emg(_) => (8, 0),
        }
    }
    fn start(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.start(timeout),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.start(timeout),
            #[cfg(feature = "emg8")]
            Self::Emg(d) => d.start(timeout),
        }
    }
    fn stop(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.stop(timeout),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.stop(timeout),
            #[cfg(feature = "emg8")]
            Self::Emg(d) => d.stop(timeout),
        }
    }
    fn close(&mut self, timeout: Duration) -> Result<(), Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => d.close(timeout),
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.close(timeout),
            #[cfg(feature = "emg8")]
            Self::Emg(d) => d.close(timeout),
        }
    }
    fn read(&mut self, timeout: Duration) -> Result<Samples, Error> {
        match self {
            #[cfg(feature = "eeg8")]
            Self::Esp32(d) => match d.snapshot().measurement {
                omnibci_sdk::session::MeasurementState::Idle => d.read(timeout),
                _ => d.read_impedance(timeout),
            },
            #[cfg(feature = "eeg32")]
            Self::Stm32(d) => d.read(timeout),
            #[cfg(feature = "emg8")]
            Self::Emg(d) => d.read(timeout),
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
            #[cfg(feature = "emg8")]
            Self::Emg(d) => d.configure_frontend(emg_config(json)?, timeout),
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
            #[cfg(feature = "emg8")]
            Self::Emg(d) => {
                let s = d.snapshot();
                let config = s.config.map(|c| {
                    serde_json::json!({
                        "sample_rate_hz": s.sample_rate_hz,
                        "mode": c.mode,
                        "enabled_mask": c.enabled_mask,
                        "rld_enabled": c.reference != 0,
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
                #[cfg(feature = "emg8")]
                "emg8" => match kind {
                    "serial" => {
                        let (port, target) = parse_emg_serial_address(address)?;
                        EmgCh585Device::connect_dongle(port, target, timeout)
                    }
                    "ble" => EmgCh585Device::connect_ble(address, timeout),
                    _ => Err(Error::InvalidConfig(
                        "esb:// endpoints require device_type='eeg32'".into(),
                    )),
                }
                .map(Backend::Emg),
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
            #[cfg(feature = "emg8")]
            Backend::Emg(_) => Err(Error::InvalidConfig(
                "EMG-8CH does not support lead-off excitation".into(),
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
                        scan.open_mask | scan.unmeasured_mask,
                        scan.clipped_mask,
                    )
                })),
            #[cfg(feature = "eeg32")]
            Backend::Stm32(_) => Err(Error::InvalidConfig(
                "ESP32 firmware impedance scan requires an ESP32 board".into(),
            )),
            #[cfg(feature = "emg8")]
            Backend::Emg(_) => Err(Error::InvalidConfig(
                "ESP32 firmware impedance scan requires an ESP32 board".into(),
            )),
        })
    }
    fn snapshot_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| Ok(d.snapshot_json()))
    }
    #[cfg(feature = "eeg32")]
    fn read_triggers_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| match d {
            #[cfg(feature = "eeg32")]
            Backend::Stm32(device) => {
                let (generation, events) = device.read_triggers()?;
                Ok(triggers_json(generation, &events).to_string())
            }
            #[cfg(feature = "eeg8")]
            Backend::Esp32(_) => Err(Error::InvalidConfig(
                "hardware trigger polling currently requires STM32".into(),
            )),
            #[cfg(feature = "emg8")]
            Backend::Emg(_) => Err(Error::InvalidConfig(
                "hardware trigger polling currently requires STM32".into(),
            )),
        })
    }
    #[cfg(feature = "emg8")]
    fn emg_battery_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| match d {
            #[cfg(feature = "emg8")]
            Backend::Emg(device) => Ok(battery_view_json(&device.battery()).to_string()),
            #[cfg(any(feature = "eeg8", feature = "eeg32"))]
            _ => Err(Error::InvalidConfig(
                "EMG battery telemetry requires device_type='emg8'".into(),
            )),
        })
    }
    #[cfg(feature = "emg8")]
    fn emg_imu_json(&self, py: Python<'_>) -> PyResult<String> {
        self.with(py, |d| match d {
            #[cfg(feature = "emg8")]
            Backend::Emg(device) => Ok(imu_view_json(&device.imu()).to_string()),
            #[cfg(any(feature = "eeg8", feature = "eeg32"))]
            _ => Err(Error::InvalidConfig(
                "EMG IMU telemetry requires device_type='emg8'".into(),
            )),
        })
    }
    #[cfg(feature = "emg8")]
    fn refresh_emg_imu_json(&self, py: Python<'_>, timeout: f64) -> PyResult<String> {
        let timeout = duration(timeout)?;
        self.with(py, |d| match d {
            #[cfg(feature = "emg8")]
            Backend::Emg(device) => {
                device.refresh_imu(timeout)?;
                Ok(imu_view_json(&device.imu()).to_string())
            }
            #[cfg(any(feature = "eeg8", feature = "eeg32"))]
            _ => Err(Error::InvalidConfig(
                "EMG IMU control requires device_type='emg8'".into(),
            )),
        })
    }
    #[cfg(feature = "emg8")]
    fn set_emg_imu_json(&self, py: Python<'_>, enabled: bool, timeout: f64) -> PyResult<String> {
        let timeout = duration(timeout)?;
        self.with(py, |d| match d {
            #[cfg(feature = "emg8")]
            Backend::Emg(device) => {
                device.set_imu(enabled, timeout)?;
                Ok(imu_view_json(&device.imu()).to_string())
            }
            #[cfg(any(feature = "eeg8", feature = "eeg32"))]
            _ => Err(Error::InvalidConfig(
                "EMG IMU control requires device_type='emg8'".into(),
            )),
        })
    }
    #[cfg(feature = "emg8")]
    fn read_emg_magnetic_json(&self, py: Python<'_>, timeout: f64) -> PyResult<String> {
        let timeout = duration(timeout)?;
        self.with(py, |d| match d {
            #[cfg(feature = "emg8")]
            Backend::Emg(device) => {
                let sample = device.read_magnetic(timeout)?;
                Ok(serde_json::to_string(&sample).unwrap())
            }
            #[cfg(any(feature = "eeg8", feature = "eeg32"))]
            _ => Err(Error::InvalidConfig(
                "EMG magnetic reading requires device_type='emg8'".into(),
            )),
        })
    }
    fn read<'py>(&self, py: Python<'py>, timeout: f64) -> PyResult<Bound<'py, PyDict>> {
        let timeout = duration(timeout)?;
        let (samples, (width, status_width)) =
            self.with(py, |d| Ok((d.read(timeout)?, d.shape())))?;
        pack_samples(py, samples, width, status_width)
    }
}

impl Drop for NativeDevice {
    fn drop(&mut self) {
        if let Ok(guard) = self.device.get_mut()
            && let Some(device) = guard.take()
        {
            let _ = std::thread::Builder::new()
                .name("omnibci-python-close".into())
                .spawn(move || drop(device));
        }
    }
}

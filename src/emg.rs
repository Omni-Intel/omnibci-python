//! PyO3 entry points and wire formatters for EMG-8CH (CH585F + ADS1298).
use crate::{
    duration,
    emg_sdk::{BlePeer, DualRigConfig, battery, imu, scan_dongle_boards},
    error::{ConfigurationError, TransportError},
    session_types::Error,
};
use pyo3::{exceptions::PyValueError, prelude::*};
use std::time::Instant;

/// Parse `PORT` or `PORT?mac=AA:BB:CC:DD:EE:FF[&addr_type=0|1]` for EMG Dongle endpoints.
pub(crate) fn parse_emg_serial_address(address: &str) -> Result<(&str, Option<BlePeer>), Error> {
    let (port, query) = match address.split_once('?') {
        Some((port, query)) => (port, Some(query)),
        None => (address, None),
    };
    if port.trim().is_empty() {
        return Err(Error::InvalidConfig(
            "EMG serial endpoint must be serial://PORT or serial://PORT?mac=AA:BB:CC:DD:EE:FF[&addr_type=1]"
                .into(),
        ));
    }
    let Some(query) = query else {
        return Ok((port, None));
    };
    let mut mac_str: Option<&str> = None;
    let mut addr_type: u8 = 1;
    let mut saw_addr_type = false;
    for pair in query.split('&') {
        let Some((key, value)) = pair.split_once('=') else {
            return Err(Error::InvalidConfig(
                "invalid query parameter in EMG serial endpoint".into(),
            ));
        };
        match key {
            "mac" => {
                if mac_str.is_some() {
                    return Err(Error::InvalidConfig(
                        "duplicate mac parameter in EMG serial endpoint".into(),
                    ));
                }
                mac_str = Some(value);
            }
            "addr_type" => {
                if saw_addr_type {
                    return Err(Error::InvalidConfig(
                        "duplicate addr_type parameter in EMG serial endpoint".into(),
                    ));
                }
                addr_type = value
                    .parse::<u8>()
                    .ok()
                    .filter(|&v| v <= 1)
                    .ok_or_else(|| Error::InvalidConfig("addr_type must be 0 or 1".into()))?;
                saw_addr_type = true;
            }
            _ => {
                return Err(Error::InvalidConfig(format!(
                    "unsupported EMG serial query key: {key}"
                )));
            }
        }
    }
    let raw_mac = mac_str.ok_or_else(|| {
        Error::InvalidConfig("EMG serial query requires mac=AA:BB:CC:DD:EE:FF".into())
    })?;
    let peer = BlePeer::parse_mac(raw_mac, addr_type).ok_or_else(|| {
        Error::InvalidConfig("invalid BLE MAC address (expected AA:BB:CC:DD:EE:FF)".into())
    })?;
    Ok((port, Some(peer)))
}

pub(crate) fn battery_view_json(view: &battery::View) -> serde_json::Value {
    let now = Instant::now();
    let sample_age_s = view
        .sampled_at
        .map(|at| now.saturating_duration_since(at).as_secs_f64());
    serde_json::json!({
        "status": view.status,
        "error": view.error,
        "sample_age_s": sample_age_s,
        "is_stale": view.is_stale(now),
        "busy": view.busy,
        "label": view.label(now),
        "detail": view.detail(now),
    })
}

fn raw_sample_json(sample: imu::RawSample, age_s: Option<f64>) -> serde_json::Value {
    serde_json::json!({
        "sequence": sample.sequence,
        "tick": sample.tick,
        "gyro_raw": sample.gyro_raw(),
        "accel_raw": sample.accel_raw(),
        "gyro_dps": sample.gyro_dps(),
        "accel_g": sample.accel_g(),
        "age_s": age_s,
    })
}

pub(crate) fn imu_view_json(view: &imu::View) -> serde_json::Value {
    let now = Instant::now();
    let history: Vec<(imu::RawSample, Instant)> = view.preview_history(now).collect();
    let fresh = view.fresh_sample(now).map(|sample| {
        let age_s = history
            .last()
            .map(|&(_, at)| now.saturating_duration_since(at).as_secs_f64());
        raw_sample_json(sample, age_s)
    });
    let samples: Vec<serde_json::Value> = history
        .into_iter()
        .map(|(sample, at)| {
            raw_sample_json(
                sample,
                Some(now.saturating_duration_since(at).as_secs_f64()),
            )
        })
        .collect();
    let stream_error = match &view.stream {
        Some(Err(err)) => Some(err.clone()),
        _ => None,
    };
    let stream_ok = matches!(&view.stream, Some(Ok(())));
    serde_json::json!({
        "supported": view.supported,
        "status": view.status,
        "busy": view.busy,
        "error": view.error,
        "stream_ok": stream_ok,
        "stream_error": stream_error,
        "is_measuring": view.is_measuring(),
        "label": view.label(),
        "fresh_sample": fresh,
        "samples": samples,
    })
}

#[pyfunction]
pub(crate) fn scan_emg_dongle_json(py: Python<'_>, port: String, timeout: f64) -> PyResult<String> {
    if port.trim().is_empty() {
        return Err(PyValueError::new_err(
            "port must be a non-empty serial port name",
        ));
    }
    let timeout = duration(timeout)?;
    let boards = py
        .detach(|| scan_dongle_boards(&port, timeout))
        .map_err(TransportError::new_err)?;
    let items: Vec<serde_json::Value> = boards
        .into_iter()
        .map(|b| {
            serde_json::json!({
                "port": port,
                "mac": b.peer.mac_string(),
                "short_id": b.peer.short_id(),
                "addr_type": b.peer.addr_type,
                "rssi_dbm": b.rssi_dbm,
            })
        })
        .collect();
    Ok(serde_json::Value::Array(items).to_string())
}

#[pyfunction]
pub(crate) fn decode_emg_battery_json(reply: Vec<u8>) -> PyResult<String> {
    let status = battery::parse(&reply).map_err(|e| ConfigurationError::new_err(e.to_string()))?;
    Ok(serde_json::to_string(&status).unwrap())
}

#[pyfunction]
pub(crate) fn check_emg_battery_capability(
    firmware: &str,
    protocol: &str,
    dongle: bool,
) -> PyResult<()> {
    battery::capability(firmware, protocol, dongle).map_err(ConfigurationError::new_err)
}

#[pyfunction]
pub(crate) fn decode_emg_imu_status_json(command: u8, reply: Vec<u8>) -> PyResult<String> {
    let status =
        imu::parse(&reply, command).map_err(|e| ConfigurationError::new_err(e.to_string()))?;
    Ok(serde_json::to_string(&status).unwrap())
}

#[pyfunction]
pub(crate) fn decode_emg_imu_sample_json(packet: Vec<u8>) -> PyResult<String> {
    let sample = imu::RawSample::parse(&packet)
        .ok_or_else(|| ConfigurationError::new_err("invalid 16-byte EMG six-axis IMU packet"))?;
    Ok(raw_sample_json(sample, None).to_string())
}

#[pyfunction]
pub(crate) fn decode_emg_magnetic_json(reply: Vec<u8>) -> PyResult<String> {
    let sample = imu::MagneticSample::parse(&reply)
        .map_err(|e| ConfigurationError::new_err(e.to_string()))?;
    Ok(serde_json::to_string(&sample).unwrap())
}

#[pyfunction]
pub(crate) fn validate_dual_emg_rig_json(json: &str) -> PyResult<()> {
    let rig: DualRigConfig =
        serde_json::from_str(json).map_err(|e| PyValueError::new_err(e.to_string()))?;
    rig.validate().map_err(ConfigurationError::new_err)
}

#[pyfunction]
pub(crate) fn swap_dual_emg_rig_json(json: &str) -> PyResult<String> {
    let mut rig: DualRigConfig =
        serde_json::from_str(json).map_err(|e| PyValueError::new_err(e.to_string()))?;
    rig.swap_sides();
    Ok(serde_json::to_string(&rig).unwrap())
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parses_plain_and_targeted_emg_serial_addresses() {
        let (port, target) = parse_emg_serial_address("COM5").unwrap();
        assert_eq!(port, "COM5");
        assert_eq!(target, None);

        let (port, target) =
            parse_emg_serial_address("COM5?mac=AA:BB:CC:DD:EE:FF&addr_type=0").unwrap();
        assert_eq!(port, "COM5");
        let peer = target.unwrap();
        assert_eq!(peer.addr_type, 0);
        assert_eq!(peer.mac_string(), "AA:BB:CC:DD:EE:FF");

        assert!(parse_emg_serial_address("").is_err());
        assert!(parse_emg_serial_address("COM5?addr_type=1").is_err());
        assert!(parse_emg_serial_address("COM5?mac=bad").is_err());
        assert!(parse_emg_serial_address("COM5?mac=AA:BB:CC:DD:EE:FF&addr_type=2").is_err());
    }
}

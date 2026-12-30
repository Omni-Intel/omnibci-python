//! Decode offline captures using the SDK parsers.
use crate::{
    error::ConfigurationError,
    samples::{pack_samples, triggers_json},
};
use omnibci_sdk::session::Samples;
use pyo3::{exceptions::PyValueError, prelude::*, types::PyDict};
use std::time::Instant;

#[cfg(feature = "eeg32")]
mod e73;

#[cfg(feature = "eeg32")]
fn stm32_records(data: Vec<u8>, is_ble: bool) -> PyResult<Vec<u8>> {
    if is_ble {
        e73::unwrap_capture(&data)
    } else {
        Ok(data)
    }
}

/// Offline decoding delegates to the same SDK parser as live acquisition.
#[pyfunction]
#[pyo3(signature = (data, gains, device_type, is_ble=false))]
pub(crate) fn decode_frames<'py>(
    py: Python<'py>,
    data: Vec<u8>,
    gains: Vec<u8>,
    device_type: &str,
    is_ble: bool,
) -> PyResult<Bound<'py, PyDict>> {
    let width = match device_type {
        #[cfg(feature = "eeg8")]
        "eeg8" => 8,
        #[cfg(feature = "eeg32")]
        "eeg32" => 32,
        _ => {
            return Err(PyValueError::new_err(
                "device_type does not match the installed backend",
            ));
        }
    };
    if gains.len() != width || gains.iter().any(|g| ![1, 2, 4, 6, 8, 12, 24].contains(g)) {
        return Err(ConfigurationError::new_err("invalid gains"));
    }
    let samples = py.detach(|| -> PyResult<Samples> {
        let (frames, sample_rate_hz) = match width {
            #[cfg(feature = "eeg32")]
            32 => {
                let data = stm32_records(data, is_ble)?;
                let mut parser = omnibci_sdk::stm32::Parser::default();
                let frames = parser.feed(&data, gains.as_slice().try_into().unwrap());
                // The parser retains validated V3 packets, including packets whose
                // sequence numbers it filters out of the decoded frames.
                const RATE_CODE_OFFSET: usize = 124;
                let mut rate_codes = parser.data_packets.iter().map(|p| p[RATE_CODE_OFFSET]);
                let code = rate_codes.next().unwrap_or(0);
                if rate_codes.any(|other| other != code) {
                    return Err(PyValueError::new_err(
                        "STM32 capture contains mixed sample rates; decode each rate separately",
                    ));
                }
                let rate = match code {
                    1 => 500,
                    2 => 1000,
                    _ => omnibci_sdk::FS,
                };
                (frames, rate)
            }
            #[cfg(feature = "eeg8")]
            8 => {
                let mut decoder = omnibci_sdk::acquisition::SampleDecoder {
                    scale: std::array::from_fn(|i| omnibci_sdk::lsb_uv(gains[i] as f32)),
                    ..Default::default()
                };
                (decoder.feed(&data, is_ble).frames, omnibci_sdk::FS)
            }
            _ => unreachable!("validated device width"),
        };
        let mut previous = None;
        let mut index = 0u64;
        let mut indices = Vec::new();
        for frame in &frames {
            index += omnibci_sdk::protocol::sequence_gap_size(previous, frame.sequence) as u64;
            indices.push(index);
            index += 1;
            previous = Some(frame.sequence);
        }
        Ok(Samples {
            generation: 0,
            frames,
            sample_indices: indices,
            received_at: Instant::now(),
            sample_rate_hz,
        })
    })?;
    let topology = match width {
        #[cfg(feature = "eeg32")]
        32 => omnibci_sdk::montage::DeviceTopology::stm32(),
        #[cfg(feature = "eeg8")]
        8 => omnibci_sdk::montage::DeviceTopology::esp32(),
        _ => unreachable!("validated device width"),
    };
    let montage = omnibci_sdk::montage::ResolvedMontage::raw(&topology)
        .map_err(crate::error::map_montage_error)?;
    pack_samples(py, samples, width, Some(&montage))
}

#[pyfunction]
#[pyo3(signature = (data, device_type="eeg32", is_ble=false))]
pub(crate) fn decode_triggers_json(
    py: Python<'_>,
    data: Vec<u8>,
    device_type: &str,
    is_ble: bool,
) -> PyResult<String> {
    py.detach(|| match device_type {
        #[cfg(feature = "eeg32")]
        "eeg32" => {
            let data = stm32_records(data, is_ble)?;
            let mut parser = omnibci_sdk::stm32::Parser::default();
            parser.feed(&data, &[24; 32]);
            Ok(triggers_json(0, &parser.events).to_string())
        }
        #[cfg(feature = "eeg8")]
        "eeg8" => {
            let mut decoder = omnibci_sdk::acquisition::SampleDecoder::default();
            let result = decoder.feed(&data, is_ble);
            Ok(triggers_json(0, &result.triggers).to_string())
        }
        _ => Err(PyValueError::new_err(
            "device_type does not match the installed backend",
        )),
    })
}

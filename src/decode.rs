//! Decode offline captures using the SDK parsers.
#[cfg(feature = "eeg32")]
use crate::samples::triggers_json;
use crate::{error::ConfigurationError, samples::pack_samples, session_types::Samples};
use pyo3::{exceptions::PyValueError, prelude::*, types::PyDict};
use std::time::Instant;

/// Offline decoding delegates to the same SDK parser as live acquisition.
#[pyfunction]
pub(crate) fn decode_frames<'py>(
    py: Python<'py>,
    data: Vec<u8>,
    gains: Vec<u8>,
    device_type: &str,
) -> PyResult<Bound<'py, PyDict>> {
    let (width, status_width) = match device_type {
        #[cfg(feature = "eeg8")]
        "eeg8" => (8, 3),
        #[cfg(feature = "eeg32")]
        "eeg32" => (32, 12),
        #[cfg(feature = "emg8")]
        "emg8" => (8, 0),
        _ => {
            return Err(PyValueError::new_err(
                "device_type does not match the installed backend",
            ));
        }
    };
    if device_type == "emg8" {
        if gains != [6_u8; 8] {
            return Err(ConfigurationError::new_err(
                "EMG-8CH offline decoder requires fixed gains of 6",
            ));
        }
    } else if gains.len() != width || gains.iter().any(|g| ![1, 2, 4, 6, 8, 12, 24].contains(g)) {
        return Err(ConfigurationError::new_err("invalid gains"));
    }
    let samples = py.detach(|| -> PyResult<Samples> {
        let (frames, sample_rate_hz) = match device_type {
            #[cfg(feature = "eeg32")]
            "eeg32" => {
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
            "eeg8" => {
                let mut decoder = omnibci_sdk::acquisition::SampleDecoder {
                    scale: std::array::from_fn(|i| omnibci_sdk::lsb_uv(gains[i] as f32)),
                    ..Default::default()
                };
                (decoder.feed(&data, false).frames, omnibci_sdk::FS)
            }
            #[cfg(feature = "emg8")]
            "emg8" => (decode_emg_v10_stream(&data), 1000),
            _ => unreachable!("validated device_type"),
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
    pack_samples(py, samples, width, status_width)
}

#[cfg(feature = "emg8")]
fn decode_emg_v10_stream(data: &[u8]) -> Vec<omnibci_sdk::protocol::EegFrame> {
    let mut decoder = crate::emg_sdk::MixedV10Decoder::default();
    let mut frames = Vec::new();
    let mut cursor = 0usize;
    while cursor + 30 <= data.len() {
        if data[cursor..cursor + 2] != [0xA5, 0x5E] {
            cursor += 1;
            continue;
        }
        let count = usize::from(data[cursor + 3]);
        if !(1..=18).contains(&count) {
            cursor += 1;
            continue;
        }
        let raw_map = u16::from_le_bytes([data[cursor + 4], data[cursor + 5]]);
        if count <= 17 && (u32::from(raw_map) >> (count - 1)) != 0 {
            cursor += 1;
            continue;
        }
        let base_len = 30 + 12 * (count - 1) + 12 * (raw_map.count_ones() as usize);
        let candidates: &[usize] = if count == 18 {
            &[base_len + 12, base_len]
        } else {
            std::slice::from_ref(&base_len)
        };
        let mut matched = None;
        for &len in candidates {
            if cursor + len <= data.len()
                && let Ok(batch) = decoder.decode(&data[cursor..cursor + len])
            {
                matched = Some((len, batch));
                break;
            }
        }
        if let Some((len, batch)) = matched {
            frames.extend(batch);
            cursor += len;
        } else {
            cursor += 1;
        }
    }
    frames
}

#[cfg(feature = "eeg32")]
#[pyfunction]
pub(crate) fn decode_triggers_json(data: Vec<u8>) -> String {
    let mut parser = omnibci_sdk::stm32::Parser::default();
    parser.feed(&data, &[24; 32]);
    triggers_json(0, &parser.events).to_string()
}

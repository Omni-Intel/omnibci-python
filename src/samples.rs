//! Convert SDK sample batches and trigger events to Python wire data.
use crate::error::TransportError;
use omnibci_sdk::montage::ResolvedMontage;
use omnibci_sdk::session::Samples;
use pyo3::{
    prelude::*,
    types::{PyBytes, PyDict},
};

pub(crate) fn pack_samples<'py>(
    py: Python<'py>,
    samples: Samples,
    width: usize,
    montage: Option<&ResolvedMontage>,
) -> PyResult<Bound<'py, PyDict>> {
    let output = PyDict::new(py);
    let n = samples.frames.len();
    let status_width = width / 8 * 3;
    let mut uv = Vec::with_capacity(n * width * 4);
    let mut counts = Vec::with_capacity(n * width * 4);
    let mut sequence = Vec::with_capacity(n * 4);
    let mut valid = Vec::with_capacity(n);
    let mut status = Vec::with_capacity(n * status_width);
    let mut mode = Vec::with_capacity(n);
    let mut indices = Vec::with_capacity(n * 8);
    for frame in &samples.frames {
        if frame.values_uv.len() != width
            || frame.raw_counts.as_ref().is_none_or(|v| v.len() != width)
            || frame.status.len() != status_width
        {
            return Err(TransportError::new_err("unexpected device sample shape"));
        }
        for value in &frame.values_uv {
            uv.extend(value.to_le_bytes());
        }
        for value in frame.raw_counts.as_ref().unwrap() {
            counts.extend(value.to_le_bytes());
        }
        sequence.extend(frame.sequence.to_le_bytes());
        valid.push(u8::from(frame.valid));
        status.extend(&frame.status);
        mode.push(frame.mode);
    }
    for index in samples.sample_indices {
        indices.extend(index.to_le_bytes());
    }
    for (key, value) in [
        ("eeg_uv", uv),
        ("raw_counts", counts),
        ("sequence", sequence),
        ("valid", valid),
        ("status", status),
        ("mode", mode),
        ("sample_indices", indices),
    ] {
        output.set_item(key, PyBytes::new(py, &value))?;
    }
    let timestamps: Vec<u8> = samples
        .frames
        .iter()
        .flat_map(|f| f.source_timestamp_us.unwrap_or(0).to_le_bytes())
        .collect();
    let timestamp_valid: Vec<u8> = samples
        .frames
        .iter()
        .map(|f| u8::from(f.source_timestamp_us.is_some()))
        .collect();
    output.set_item("source_timestamp_us", PyBytes::new(py, &timestamps))?;
    output.set_item("source_timestamp_valid", PyBytes::new(py, &timestamp_valid))?;
    output.set_item("channel_count", width)?;
    output.set_item("status_width", status_width)?;
    output.set_item("generation", samples.generation)?;
    output.set_item("sample_rate_hz", samples.sample_rate_hz)?;
    output.set_item(
        "received_age_s",
        samples.received_at.elapsed().as_secs_f64(),
    )?;
    if let Some(montage) = montage {
        let montage_json = serde_json::to_string(montage)
            .map_err(|err| TransportError::new_err(err.to_string()))?;
        output.set_item("montage_json", montage_json)?;
    }
    Ok(output)
}

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
fn trigger_event_json(
    generation: u64,
    event: &omnibci_sdk::protocol::EegTrigger,
) -> serde_json::Value {
    serde_json::json!({
        "generation": generation,
        "code": event.code,
        "sequence": event.sequence,
        "source_timestamp_ms": event.source_timestamp_ms,
        "timing": event.timing.as_ref().map(|timing| serde_json::json!({
            "trigger_timestamp_us": timing.trigger_timestamp_us,
            "anchor_timestamp_us": timing.anchor_timestamp_us,
        })),
    })
}

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
pub(crate) fn triggers_json(
    generation: u64,
    events: &[omnibci_sdk::protocol::EegTrigger],
) -> serde_json::Value {
    let events = events
        .iter()
        .map(|event| trigger_event_json(generation, event))
        .collect::<Vec<_>>();
    serde_json::json!({"generation": generation, "events": events})
}

#[cfg(feature = "eeg8")]
pub(crate) fn trigger_batches_json(
    generation: u64,
    events: &[(u64, omnibci_sdk::protocol::EegTrigger)],
) -> serde_json::Value {
    let events = events
        .iter()
        .map(|(event_gen, event)| trigger_event_json(*event_gen, event))
        .collect::<Vec<_>>();
    serde_json::json!({"generation": generation, "events": events})
}

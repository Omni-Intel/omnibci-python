//! PyO3 bridge for offline and session montage operations.
use crate::error::{ConfigurationError, map_montage_error};
use omnibci_sdk::montage::{
    DeviceTopology, MontageError, MontageSelection, MontageSpec, MontageState, SignalKind,
    get_montage, list_montages,
};
use pyo3::{exceptions::PyValueError, prelude::*};
use serde::Deserialize;

#[derive(Deserialize)]
#[serde(deny_unknown_fields)]
struct TopologyWire {
    target: String,
    channel_count: usize,
    #[serde(default)]
    physical_channels: Vec<usize>,
    #[serde(default)]
    base_labels: Vec<String>,
    #[serde(default)]
    base_kinds: Vec<SignalKind>,
    #[serde(default)]
    is_offset_slot: bool,
    #[serde(default)]
    is_external_stream: bool,
}

impl TopologyWire {
    fn into_topology(self) -> Result<DeviceTopology, MontageError> {
        DeviceTopology::validate_channel_count(self.channel_count)?;
        let physical_channels = if self.physical_channels.is_empty() {
            (1..=self.channel_count).collect()
        } else {
            self.physical_channels
        };
        let base_labels = if self.base_labels.is_empty() {
            physical_channels
                .iter()
                .map(|ch| format!("CH{ch}"))
                .collect()
        } else {
            self.base_labels
        };
        let base_kinds = if self.base_kinds.is_empty() {
            let kind = match self.target.trim().to_ascii_lowercase().as_str() {
                "emg" | "emg_8ch" => SignalKind::Emg,
                "lsl" => SignalKind::Unknown,
                _ if self.is_external_stream => SignalKind::Unknown,
                _ => SignalKind::Eeg,
            };
            vec![kind; self.channel_count]
        } else {
            self.base_kinds
        };
        Ok(DeviceTopology {
            target: self.target,
            channel_count: self.channel_count,
            physical_channels,
            base_labels,
            base_kinds,
            is_offset_slot: self.is_offset_slot,
            is_external_stream: self.is_external_stream,
        })
    }
}

#[derive(Deserialize)]
struct ResolvedChannelWire {
    index: usize,
    physical_name: String,
    name: String,
    #[serde(default)]
    electrode: Option<String>,
}

#[derive(Deserialize)]
struct ResolvedMontageWire {
    channels: Vec<ResolvedChannelWire>,
}

pub(crate) fn parse_selection_json(selection_json: &str) -> PyResult<MontageSelection> {
    match decode_selection(selection_json)? {
        MontageSelection::Spec(spec) => {
            MontageSelection::from_spec(spec).map_err(map_montage_error)
        }
        selection => Ok(selection),
    }
}

fn decode_selection(selection_json: &str) -> PyResult<MontageSelection> {
    let value: serde_json::Value = serde_json::from_str(selection_json).map_err(|err| {
        ConfigurationError::new_err(format!("invalid montage selection JSON: {err}"))
    })?;
    match value {
        serde_json::Value::String(s) => {
            let trimmed = s.trim();
            if trimmed.eq_ignore_ascii_case("raw") {
                Ok(MontageSelection::Raw)
            } else if trimmed.eq_ignore_ascii_case("auto") {
                Ok(MontageSelection::Auto)
            } else {
                Ok(MontageSelection::Id(trimmed.to_owned()))
            }
        }
        serde_json::Value::Object(mut map) => {
            if map.len() != 1
                && ["id", "montage_id", "toml", "spec"]
                    .iter()
                    .any(|key| map.contains_key(*key))
            {
                return Err(ConfigurationError::new_err(
                    "a selection wrapper must contain exactly one field",
                ));
            }
            if let Some((key, id_val)) = ["id", "montage_id"]
                .into_iter()
                .find_map(|key| map.remove(key).map(|v| (key, v)))
            {
                let id = id_val.as_str().ok_or_else(|| {
                    ConfigurationError::new_err(format!(
                        "montage selection '{key}' must be a string"
                    ))
                })?;
                return Ok(MontageSelection::Id(id.to_owned()));
            }
            if let Some(toml_val) = map.remove("toml") {
                let toml_text = toml_val.as_str().ok_or_else(|| {
                    ConfigurationError::new_err("montage selection 'toml' must be a string")
                })?;
                let spec = MontageSpec::from_toml(toml_text).map_err(map_montage_error)?;
                return Ok(MontageSelection::Spec(spec));
            }
            if let Some(spec_val) = map.remove("spec") {
                let spec: MontageSpec = serde_json::from_value(spec_val).map_err(|err| {
                    ConfigurationError::new_err(format!("invalid montage spec: {err}"))
                })?;
                return Ok(MontageSelection::Spec(spec));
            }
            let spec: MontageSpec = serde_json::from_value(serde_json::Value::Object(map))
                .map_err(|err| {
                    ConfigurationError::new_err(format!("invalid montage selection: {err}"))
                })?;
            Ok(MontageSelection::Spec(spec))
        }
        _ => Err(ConfigurationError::new_err(
            "montage selection must be a string or JSON object",
        )),
    }
}

pub(crate) fn parse_signal_kind(kind: &str) -> PyResult<SignalKind> {
    match kind.trim().to_ascii_uppercase().as_str() {
        "EEG" => Ok(SignalKind::Eeg),
        "EOG" => Ok(SignalKind::Eog),
        "EMG" => Ok(SignalKind::Emg),
        "ECG" => Ok(SignalKind::Ecg),
        "AUX" => Ok(SignalKind::Aux),
        "BIPOLAR" => Ok(SignalKind::Bipolar),
        "NC" => Ok(SignalKind::Nc),
        "UNKNOWN" => Ok(SignalKind::Unknown),
        other => Err(PyValueError::new_err(format!(
            "unknown signal kind {other:?}"
        ))),
    }
}

#[pyfunction]
pub(crate) fn list_montages_json() -> PyResult<String> {
    serde_json::to_string(&list_montages())
        .map_err(|err| ConfigurationError::new_err(err.to_string()))
}

#[pyfunction]
pub(crate) fn get_montage_json(id: &str) -> PyResult<String> {
    let spec = get_montage(id)
        .ok_or_else(|| map_montage_error(MontageError::UnknownMontage(id.to_owned())))?;
    serde_json::to_string(spec).map_err(|err| ConfigurationError::new_err(err.to_string()))
}

#[pyfunction]
pub(crate) fn parse_montage_toml_json(toml_text: &str) -> PyResult<String> {
    let spec = MontageSpec::from_toml(toml_text).map_err(map_montage_error)?;
    serde_json::to_string(&spec).map_err(|err| ConfigurationError::new_err(err.to_string()))
}

#[pyfunction]
pub(crate) fn resolve_montage_json(spec_or_id_json: &str, topology_json: &str) -> PyResult<String> {
    let topology_wire: TopologyWire = serde_json::from_str(topology_json)
        .map_err(|err| ConfigurationError::new_err(format!("invalid topology JSON: {err}")))?;
    let topology = topology_wire.into_topology().map_err(map_montage_error)?;
    let selection = parse_selection_json(spec_or_id_json)?;
    let resolved = MontageState::new(topology)
        .map_err(map_montage_error)?
        .set_montage(selection)
        .map_err(map_montage_error)?;
    serde_json::to_string(resolved.as_ref())
        .map_err(|err| ConfigurationError::new_err(err.to_string()))
}

#[pyfunction]
pub(crate) fn montage_channel_index(resolved_json: &str, query: &str) -> PyResult<usize> {
    let resolved: ResolvedMontageWire = serde_json::from_str(resolved_json).map_err(|err| {
        ConfigurationError::new_err(format!("invalid resolved montage JSON: {err}"))
    })?;
    let query = query.trim();
    if query.is_empty() {
        return Err(map_montage_error(MontageError::ChannelNotFound(
            query.to_owned(),
        )));
    }
    let mut matches = Vec::new();
    for ch in &resolved.channels {
        let matched = ch.physical_name.eq_ignore_ascii_case(query)
            || ch.name.eq_ignore_ascii_case(query)
            || ch
                .electrode
                .as_deref()
                .is_some_and(|elec| elec.eq_ignore_ascii_case(query));
        if matched {
            matches.push(ch.index);
        }
    }
    match matches.as_slice() {
        [] => Err(map_montage_error(MontageError::ChannelNotFound(
            query.to_owned(),
        ))),
        [index] => Ok(*index),
        _ => Err(map_montage_error(MontageError::AmbiguousChannel {
            query: query.to_owned(),
            matches,
        })),
    }
}

//! M6 explicit ODMP 1.0 maintenance pilot bindings (isolated from acquisition).
use crate::error::{InvalidStateError, TransportError};
use pyo3::{exceptions::PyValueError, prelude::*};

fn parse_uid(uid: &str) -> PyResult<[u8; 16]> {
    if uid.len() != 32 || !uid.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(PyValueError::new_err("invalid 32-hex Device UID"));
    }
    let v = u128::from_str_radix(uid, 16)
        .map_err(|_| PyValueError::new_err("invalid 32-hex Device UID"))?;
    if v == 0 || v == u128::MAX {
        return Err(PyValueError::new_err("unprovisioned Device UID"));
    }
    Ok(v.to_be_bytes())
}

fn parse_hex_16(raw: &str, name: &str) -> PyResult<[u8; 16]> {
    if raw.len() != 32 || !raw.bytes().all(|b| b.is_ascii_hexdigit()) {
        return Err(PyValueError::new_err(format!("invalid 32-hex {name}")));
    }
    let v = u128::from_str_radix(raw, 16)
        .map_err(|_| PyValueError::new_err(format!("invalid 32-hex {name}")))?;
    if v == 0 {
        return Err(PyValueError::new_err(format!("{name} must be non-zero")));
    }
    Ok(v.to_be_bytes())
}

fn hex_lower(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

fn make_job_id(opt: Option<String>) -> PyResult<[u8; 16]> {
    if let Some(s) = opt {
        return parse_hex_16(&s, "job_id");
    }
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_err(|e| InvalidStateError::new_err(e.to_string()))?
        .as_nanos();
    let mut id = nanos.to_le_bytes();
    if id == [0; 16] {
        id[0] = 1;
    }
    Ok(id)
}

#[pyfunction]
pub(crate) fn inspect_odmx_maintenance_json(
    py: Python<'_>,
    host: String,
    port: u16,
    target: u8,
    timeout: f64,
) -> PyResult<String> {
    if host.trim().is_empty() || port == 0 {
        return Err(PyValueError::new_err(
            "provide a valid host and non-zero port",
        ));
    }
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_m6_maintenance))]
    {
        let _ = (py, target, timeout);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks ODMP M6 maintenance APIs",
        ))
    }
    #[cfg(sdk_m6_maintenance)]
    py.detach(move || {
        use omnibci_sdk::{
            discovery::{Cancellation, MaintenancePilot},
            protocol::oddp::{self, Discovery, Route},
        };
        use std::{net::TcpStream, time::Instant};

        let addr: std::net::SocketAddr = format!("{host}:{port}")
            .parse()
            .map_err(|_| PyValueError::new_err("expected loopback IP:port"))?;
        let cancel = Cancellation::default();
        // Read UID safely first via read-only ODDP GET_IDENTITY, then bind MaintenancePilot.
        let uid = {
            let snap = omnibci_sdk::discovery::inspect_odmx_tcp_typed(
                addr,
                Route::UsbNetwork,
                &[],
                &cancel,
                timeout,
            )
            .map_err(|e| TransportError::new_err(e.to_string()))?;
            let _ = (
                TcpStream::connect_timeout,
                Discovery::new,
                oddp::target::BOARD,
            );
            snap.board_uid()
                .ok_or_else(|| InvalidStateError::new_err("missing persistent board UID"))?
        };
        let mut pilot = MaintenancePilot::inspect(addr, uid, target, &cancel, timeout)
            .map_err(|e| TransportError::new_err(e.to_string()))?;
        let state = *pilot.state();
        let dl = Instant::now() + timeout;
        let mut client = pilot
            .client()
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let info = client
            .read_info(dl)
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let health = client
            .read_health(dl)
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        Ok(serde_json::json!({
            "target": state.target,
            "boot_id": state.path.boot_id.to_string(),
            "path_id": state.path.path_id,
            "profile": state.profile,
            "info": info,
            "health": health,
        })
        .to_string())
    })
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub(crate) fn export_odmx_log_json(
    py: Python<'_>,
    host: String,
    port: u16,
    expected_uid: String,
    job_id_hex: Option<String>,
    max_bytes: usize,
    local_authorized: bool,
    timeout: f64,
) -> PyResult<String> {
    let uid_bytes = parse_uid(&expected_uid)?;
    let job_id = make_job_id(job_id_hex)?;
    if max_bytes == 0 || max_bytes > 1_048_576 {
        return Err(PyValueError::new_err("max_bytes must be 1..=1048576"));
    }
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_m6_maintenance))]
    {
        let _ = (py, host, port, uid_bytes, job_id, local_authorized, timeout);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks ODMP M6 maintenance APIs",
        ))
    }
    #[cfg(sdk_m6_maintenance)]
    py.detach(move || {
        use omnibci_sdk::{
            discovery::{Cancellation, MaintenancePilot},
            protocol::{
                oddp::DeviceUid,
                odmp::{ChannelAuth, OpenMode, Purpose},
            },
        };
        use std::time::Instant;

        let addr: std::net::SocketAddr = format!("{host}:{port}")
            .parse()
            .map_err(|_| PyValueError::new_err("expected loopback IP:port"))?;
        let uid =
            DeviceUid::from_bytes(uid_bytes).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let cancel = Cancellation::default();
        let mut pilot = MaintenancePilot::inspect(addr, uid, 1, &cancel, timeout)
            .map_err(|e| TransportError::new_err(e.to_string()))?;
        let dl = Instant::now() + timeout;
        let mut client = pilot
            .client()
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let auth = ChannelAuth {
            local_authorized,
            authenticated_channel: false,
            confidential_channel: false,
        };
        client
            .open(Purpose::LogRead, OpenMode::New, 30, job_id, auth, dl)
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let text = client.export_log(max_bytes, dl);
        let _ = client.close(dl);
        let text = text.map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        Ok(serde_json::json!({
            "target": 1,
            "bytes": text.len(),
            "text": text,
        })
        .to_string())
    })
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub(crate) fn list_odmx_records_json(
    py: Python<'_>,
    host: String,
    port: u16,
    expected_uid: String,
    job_id_hex: Option<String>,
    local_authorized: bool,
    confidential_channel: bool,
    timeout: f64,
) -> PyResult<String> {
    let uid_bytes = parse_uid(&expected_uid)?;
    let job_id = make_job_id(job_id_hex)?;
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_m6_maintenance))]
    {
        let _ = (
            py,
            host,
            port,
            uid_bytes,
            job_id,
            local_authorized,
            confidential_channel,
            timeout,
        );
        Err(InvalidStateError::new_err(
            "the linked SDK lacks ODMP M6 maintenance APIs",
        ))
    }
    #[cfg(sdk_m6_maintenance)]
    py.detach(move || {
        use omnibci_sdk::{
            discovery::{Cancellation, MaintenancePilot},
            protocol::{
                oddp::DeviceUid,
                odmp::{ChannelAuth, OpenMode, Purpose},
            },
        };
        use std::time::Instant;

        let addr: std::net::SocketAddr = format!("{host}:{port}")
            .parse()
            .map_err(|_| PyValueError::new_err("expected loopback IP:port"))?;
        let uid =
            DeviceUid::from_bytes(uid_bytes).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let cancel = Cancellation::default();
        let mut pilot = MaintenancePilot::inspect(addr, uid, 1, &cancel, timeout)
            .map_err(|e| TransportError::new_err(e.to_string()))?;
        let dl = Instant::now() + timeout;
        let mut client = pilot
            .client()
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let auth = ChannelAuth {
            local_authorized,
            authenticated_channel: false,
            confidential_channel,
        };
        client
            .open(Purpose::RecordExport, OpenMode::New, 30, job_id, auth, dl)
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let entries = client.list_records(dl);
        let _ = client.close(dl);
        let entries = entries.map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let json_entries: Vec<_> = entries
            .into_iter()
            .map(|e| {
                serde_json::json!({
                    "record_id_hex": hex_lower(&e.record_id),
                    "size": e.size.to_string(),
                    "sha256_hex": hex_lower(&e.sha256),
                    "format": e.format,
                    "flags": e.flags,
                })
            })
            .collect();
        serde_json::to_string(&json_entries).map_err(|e| InvalidStateError::new_err(e.to_string()))
    })
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub(crate) fn export_odmx_record_json(
    py: Python<'_>,
    host: String,
    port: u16,
    expected_uid: String,
    record_id_hex: String,
    job_id_hex: Option<String>,
    local_authorized: bool,
    confidential_channel: bool,
    timeout: f64,
) -> PyResult<(String, Vec<u8>)> {
    let uid_bytes = parse_uid(&expected_uid)?;
    let rec_id = parse_hex_16(&record_id_hex, "record_id")?;
    let job_id = make_job_id(job_id_hex)?;
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_m6_maintenance))]
    {
        let _ = (
            py,
            host,
            port,
            uid_bytes,
            rec_id,
            job_id,
            local_authorized,
            confidential_channel,
            timeout,
        );
        Err(InvalidStateError::new_err(
            "the linked SDK lacks ODMP M6 maintenance APIs",
        ))
    }
    #[cfg(sdk_m6_maintenance)]
    py.detach(move || {
        use omnibci_sdk::{
            discovery::{Cancellation, MaintenancePilot},
            protocol::{
                oddp::DeviceUid,
                odmp::{ChannelAuth, OpenMode, Purpose},
            },
        };
        use std::time::Instant;

        let addr: std::net::SocketAddr = format!("{host}:{port}")
            .parse()
            .map_err(|_| PyValueError::new_err("expected loopback IP:port"))?;
        let uid =
            DeviceUid::from_bytes(uid_bytes).map_err(|e| PyValueError::new_err(e.to_string()))?;
        let cancel = Cancellation::default();
        let mut pilot = MaintenancePilot::inspect(addr, uid, 1, &cancel, timeout)
            .map_err(|e| TransportError::new_err(e.to_string()))?;
        let dl = Instant::now() + timeout;
        let mut client = pilot
            .client()
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let auth = ChannelAuth {
            local_authorized,
            authenticated_channel: false,
            confidential_channel,
        };
        client
            .open(Purpose::RecordExport, OpenMode::New, 30, job_id, auth, dl)
            .map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let result = (|| {
            let entries = client.list_records(dl)?;
            let target_entry = entries
                .into_iter()
                .find(|e| e.record_id == rec_id)
                .ok_or(omnibci_sdk::protocol::WireError::Stale)?;
            client.export_record(&target_entry, dl)
        })();
        let _ = client.close(dl);
        let exported = result.map_err(|e| InvalidStateError::new_err(e.to_string()))?;
        let meta = serde_json::json!({
            "record_id_hex": hex_lower(&exported.entry.record_id),
            "size": exported.entry.size.to_string(),
            "sha256_hex": hex_lower(&exported.entry.sha256),
            "format": exported.entry.format,
            "flags": exported.entry.flags,
        })
        .to_string();
        Ok((meta, exported.bytes))
    })
}

#[pyfunction]
pub(crate) fn check_odmp_manifest_file_json(
    manifest_192: Vec<u8>,
    image_bytes: Vec<u8>,
) -> PyResult<String> {
    #[cfg(not(sdk_m6_maintenance))]
    {
        let _ = (manifest_192, image_bytes);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks ODMP M6 maintenance APIs",
        ))
    }
    #[cfg(sdk_m6_maintenance)]
    {
        let m = omnibci_sdk::protocol::odmp::Manifest::parse(&manifest_192)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        m.check_file(&image_bytes)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        Ok(serde_json::json!({
            "manifest_sha256": hex_lower(&m.digest()),
            "target": m.target(),
            "backend": m.backend(),
            "layout": m.layout(),
            "generation": m.generation().to_string(),
            "image_size": m.image_size(),
        })
        .to_string())
    }
}

#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub(crate) fn evaluate_odmp_boot_report_json(
    manifest_192: Vec<u8>,
    target: u8,
    original_uid: String,
    previous_boot: u64,
    job_id_hex: String,
    expected_slot: u8,
    through_bridge: bool,
    info_40: Vec<u8>,
    boot_report_96: Vec<u8>,
    original_board_uid: Option<String>,
    current_board_uid: Option<String>,
) -> PyResult<String> {
    let uid = omnibci_sdk::protocol::oddp::DeviceUid::from_bytes(parse_uid(&original_uid)?)
        .map_err(|e| PyValueError::new_err(e.to_string()))?;
    let job = parse_hex_16(&job_id_hex, "job_id")?;
    let parse_board = |s: Option<String>| -> PyResult<_> {
        match (target, s) {
            (3, None) => Ok(None),
            (3, Some(_)) | (_, None) => {
                Err(PyValueError::new_err("invalid board evidence for target"))
            }
            (_, Some(raw)) => {
                let board = omnibci_sdk::protocol::oddp::DeviceUid::from_bytes(parse_uid(&raw)?)
                    .map_err(|e| PyValueError::new_err(e.to_string()))?;
                if target == 1 && board != uid {
                    return Err(PyValueError::new_err("controller and board UID differ"));
                }
                Ok(Some(board))
            }
        }
    };
    let original_board = parse_board(original_board_uid)?;
    let current_board = parse_board(current_board_uid)?;
    #[cfg(not(sdk_m6_maintenance))]
    {
        let _ = (
            manifest_192,
            target,
            uid,
            previous_boot,
            original_board,
            current_board,
            job,
            expected_slot,
            through_bridge,
            info_40,
            boot_report_96,
        );
        Err(InvalidStateError::new_err(
            "the linked SDK lacks ODMP M6 maintenance APIs",
        ))
    }
    #[cfg(sdk_m6_maintenance)]
    {
        let m = omnibci_sdk::protocol::odmp::Manifest::parse(&manifest_192)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        let info = omnibci_sdk::protocol::odmp::Info::parse(&info_40)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        let reconnect = omnibci_sdk::protocol::odmp::Reconnect {
            original_uid: uid,
            previous_boot,
            job,
            expected_slot,
            through_bridge,
            board_uid: original_board,
        };
        let verdict = reconnect
            .evaluate(&m, target, current_board, &info, &boot_report_96)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        serde_json::to_string(&verdict).map_err(|e| InvalidStateError::new_err(e.to_string()))
    }
}

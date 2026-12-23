//! M5 explicit ODMX TCP inspection, RK3506 recording cycle and Band IMU decoding.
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

#[pyfunction]
pub(crate) fn inspect_odmx_tcp_json(
    py: Python<'_>,
    host: String,
    port: u16,
    features: Vec<u16>,
    include_health: bool,
    timeout: f64,
) -> PyResult<String> {
    if host.trim().is_empty() || port == 0 || features.len() > 128 || features.contains(&0xffff) {
        return Err(PyValueError::new_err(
            "provide a valid host, non-zero port and at most 128 valid feature IDs",
        ));
    }
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_m5_tasks))]
    {
        let _ = (py, include_health, timeout);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks ODMX TCP inspection",
        ))
    }
    #[cfg(sdk_m5_tasks)]
    py.detach(move || {
        use omnibci_sdk::{
            discovery::{
                Cancellation, inspect_odmx_health_tcp_typed, inspect_odmx_tcp_typed,
            },
            protocol::oddp::Route,
        };
        let addr: std::net::SocketAddr = format!("{host}:{port}")
            .parse()
            .map_err(|_| PyValueError::new_err("expected IP:port address"))?;
        let route = Route::UsbNetwork;
        let cancel = Cancellation::default();
        let (snap, health) = if include_health {
            let (s, h) = inspect_odmx_health_tcp_typed(addr, route, &features, &cancel, timeout)
                .map_err(|e| TransportError::new_err(e.to_string()))?;
            (s, Some(h))
        } else {
            let s = inspect_odmx_tcp_typed(addr, route, &features, &cancel, timeout)
                .map_err(|e| TransportError::new_err(e.to_string()))?;
            (s, None)
        };
        let archived = snap.archive();
        let target = crate::inspection::target_json(
            &addr.to_string(),
            &archived,
            0,
            &features,
        )?;
        let health_json = health.map(|h| {
            serde_json::json!({
                "known": h.known,
                "passed": h.passed,
                "faults": h.fault,
                "uptime_s": h.uptime_s,
            })
        });
        Ok(serde_json::json!({
            "address": addr.to_string(),
            "target": target,
            "health": health_json,
        })
        .to_string())
    })
}

/// Execute an explicit RK3506 loopback ODMX cycle:
/// 1) START primary recording (`0x005D`, independent=true)
/// 2) Subscribe `0x0062` preview, optionally insert a 16-bit software marker (`0x0058`),
///    read preview blocks, STOP preview and prove primary recording stays active
/// 3) Close TCP, reconnect, `identify_recording`, explicitly `stop_recording`, and return
///    distinct preview and recording durability summaries.
#[pyfunction]
#[allow(clippy::too_many_arguments)]
pub(crate) fn rk3506_record_cycle_json(
    py: Python<'_>,
    host: String,
    port: u16,
    expected_uid: String,
    marker_code: Option<u16>,
    preview_blocks: u32,
    timeout: f64,
) -> PyResult<String> {
    let uid_bytes = parse_uid(&expected_uid)?;
    if preview_blocks == 0 || preview_blocks > 64 {
        return Err(PyValueError::new_err("preview_blocks must be 1..=64"));
    }
    let timeout = crate::config::duration(timeout)?;
    #[cfg(not(sdk_m5_tasks))]
    {
        let _ = (py, host, port, uid_bytes, marker_code, timeout);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks RK3506 M5 recorder reports",
        ))
    }
    #[cfg(sdk_m5_tasks)]
    py.detach(move || {
        use omnibci_sdk::{
            discovery::{
                Cancellation, RecorderMarkerInfo, RecorderPilot, RecorderPreviewReport,
                RecorderStopReport, format_record_id_hex,
            },
            protocol::{WireError, oddp::DeviceUid, odsp::Block},
        };
        use std::time::Instant;

        fn compute_missing_ranges(
            end: Option<omnibci_sdk::protocol::odsp::End>,
            spans: &mut [(u64, u64)],
            sent_not_received: Option<u64>,
            source_missing: Option<u64>,
        ) -> Vec<(String, String)> {
            if sent_not_received == Some(0) && source_missing == Some(0) {
                return Vec::new();
            }
            let Some(end) = end else {
                return Vec::new();
            };
            spans.sort_unstable();
            let mut cursor = end.start;
            let mut missing = Vec::new();
            for &(s, e) in spans.iter() {
                if s > cursor {
                    let gap_end = s.min(end.end);
                    if gap_end > cursor {
                        missing.push((cursor.to_string(), gap_end.to_string()));
                    }
                }
                cursor = cursor.max(e.min(end.end));
                if cursor >= end.end {
                    break;
                }
            }
            if cursor < end.end {
                missing.push((cursor.to_string(), end.end.to_string()));
            }
            missing
        }

        let addr: std::net::SocketAddr = format!("{host}:{port}")
            .parse()
            .map_err(|_| PyValueError::new_err("expected loopback IP:port"))?;
        let uid = DeviceUid::from_bytes(uid_bytes)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        let cancel = Cancellation::default();
        let deadline = || Instant::now() + timeout;

        let step = |label: &str, e: WireError| {
            InvalidStateError::new_err(format!("{label}: {e}"))
        };

        // Session 1: start independent recording, subscribe preview, optional marker, unsubscribe.
        let mut p1 = RecorderPilot::inspect(addr, uid, &cancel, timeout)
            .map_err(|e| TransportError::new_err(format!("p1.inspect: {e}")))?;
        let boot_id = p1
            .snapshot()
            .board()
            .and_then(|b| b.path)
            .map(|p| p.boot_id)
            .ok_or_else(|| InvalidStateError::new_err("missing boot_id"))?;
        let (record_id, preview_report) = {
            let (mut ctl, dir, preview) = p1
                .controller()
                .map_err(|e| step("p1.controller", e))?;
            ctl.open(15, deadline())
                .map_err(|e| step("p1.open", e))?;
            let task_id = ctl
                .start_recording(dir, 0x7f, 3, true, deadline())
                .map_err(|e| step("p1.start_recording", e))?;
            let status = loop {
                let s = ctl
                    .task_status(deadline())
                    .map_err(|e| step("p1.task_status", e))?;
                if s.phase != 1 {
                    break s;
                }
                std::thread::sleep(std::time::Duration::from_millis(20));
            };
            if status.phase != 2 {
                return Err(InvalidStateError::new_err(format!(
                    "p1.task_status unexpected phase={} result={} count={}",
                    status.phase, status.result, status.count
                )));
            }
            let record_id = ctl
                .recording_identity(deadline())
                .map_err(|e| step("p1.recording_identity", e))?;
            let epoch = ctl
                .start(preview, deadline())
                .map_err(|e| step("p1.start_preview", e))?;
            let mut receiver = ctl
                .receiver(128)
                .map_err(|e| step("p1.receiver", e))?;
            let mut markers = Vec::new();
            if let Some(code) = marker_code {
                let mid = ctl
                    .insert_recording_marker(record_id, code, deadline())
                    .map_err(|e| step("p1.insert_marker", e))?;
                let receipt = loop {
                    match ctl.marker_result(mid, deadline()) {
                        Ok(r) => break r,
                        Err(WireError::Pending) => {
                            std::thread::sleep(std::time::Duration::from_millis(20));
                        }
                        Err(e) => return Err(step("p1.marker_result", e)),
                    }
                };
                markers.push(RecorderMarkerInfo {
                    event_id: receipt.event_id,
                    tick: receipt.tick.to_string(),
                    clock_id: receipt.clock_id,
                });
            }
            let mut data_blocks = 0u32;
            let mut received_spans = Vec::new();
            while data_blocks < preview_blocks {
                let (_, frame) = ctl
                    .next_public_block(&mut receiver, deadline())
                    .map_err(|e| step("p1.next_public_block(data)", e))?;
                let blk = Block::decode(&frame)
                    .map_err(|e| step("p1.block_decode(data)", e))?;
                if blk.stream == 1 && blk.kind == 1 {
                    received_spans.push((blk.first, blk.first + u64::from(blk.count)));
                    data_blocks += 1;
                }
            }
            let stopped = ctl
                .stop(epoch, deadline())
                .map_err(|e| step("p1.stop_preview", e))?;
            loop {
                let (_, frame) = ctl
                    .next_public_block(&mut receiver, deadline())
                    .map_err(|e| step("p1.next_public_block(end)", e))?;
                let blk = Block::decode(&frame)
                    .map_err(|e| step("p1.block_decode(end)", e))?;
                if blk.stream == 1 && blk.kind == 1 {
                    received_spans.push((blk.first, blk.first + u64::from(blk.count)));
                }
                if blk.kind == 3 {
                    break;
                }
            }
            let report = receiver
                .report(1)
                .map_err(|e| step("p1.receiver_report", e))?;
            let missing = compute_missing_ranges(
                report.terminal,
                &mut received_spans,
                report.sent_not_received,
                report.source_missing,
            );
            let state_after = ctl
                .state(deadline())
                .map_err(|e| step("p1.state_after", e))?;
            let still_active = state_after.state == 3
                && state_after.flags & 8 != 0
                && state_after.task_id == task_id;
            (
                record_id,
                RecorderPreviewReport {
                    record_id_hex: format_record_id_hex(&record_id),
                    task_id,
                    boot_id: boot_id.to_string(),
                    preview_epoch: epoch,
                    stopped_applicable: stopped.applicable,
                    unique_records: report.unique,
                    emitted_records: report.terminal.map_or(0, |t| t.emitted),
                    missing_ranges: missing,
                    preview_dropped: report.preview_drops,
                    markers,
                    recording_still_active: still_active,
                },
            )
        };
        drop(p1);

        // Session 2: reconnect, re-identify running record, explicitly stop and inspect durability.
        let mut p2 = RecorderPilot::inspect(addr, uid, &cancel, timeout)
            .map_err(|e| TransportError::new_err(format!("p2.inspect: {e}")))?;
        let stop_report = {
            let (mut ctl, _, _) = p2
                .controller()
                .map_err(|e| step("p2.controller", e))?;
            ctl.open(15, deadline())
                .map_err(|e| step("p2.open", e))?;
            ctl.identify_recording(record_id, deadline())
                .map_err(|e| step("p2.identify_recording", e))?;
            let stop_status = match ctl.stop_recording(record_id, deadline()) {
                Ok(s) => s,
                Err(WireError::Pending) => loop {
                    match ctl.reconcile_task(deadline()) {
                        Ok(s) => break s,
                        Err(WireError::Pending) => {
                            std::thread::sleep(std::time::Duration::from_millis(20));
                        }
                        Err(e) => return Err(step("p2.reconcile_task", e)),
                    }
                },
                Err(e) => return Err(step("p2.stop_recording", e)),
            };
            let summary = ctl
                .recording_summary(record_id, deadline())
                .map_err(|e| step("p2.recording_summary", e))?;
            let _ = ctl.release_task(deadline());
            let session_closed = Some(ctl.close(deadline()).is_ok());
            RecorderStopReport {
                task_id: stop_status.id,
                record_id_hex: format_record_id_hex(&record_id),
                closed: summary.closed,
                durable: summary.durable,
                error: summary.error,
                lost: summary.lost.to_string(),
                records: summary.records.to_string(),
                bytes: summary.bytes.to_string(),
                session_closed,
            }
        };

        Ok(serde_json::json!({
            "preview": preview_report,
            "stop": stop_report,
        })
        .to_string())
    })
}

#[pyfunction]
pub(crate) fn decode_band_imu_status_json(command: u8, raw: Vec<u8>) -> PyResult<String> {
    #[cfg(not(sdk_m5_tasks))]
    {
        let _ = (command, raw);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks Band IMU status decoding",
        ))
    }
    #[cfg(sdk_m5_tasks)]
    {
        let status = omnibci_sdk::protocol::odsp::ImuStatus::parse(command, &raw)
            .map_err(|e| PyValueError::new_err(e.to_string()))?;
        serde_json::to_string(&status.outcome())
            .map_err(|e| InvalidStateError::new_err(e.to_string()))
    }
}

#[pyfunction]
pub(crate) fn decode_band_imu_packets_json(
    generation: u64,
    accel_range_g: u16,
    gyro_range_dps: u16,
    packets: Vec<Vec<u8>>,
) -> PyResult<String> {
    #[cfg(not(sdk_m5_tasks))]
    {
        let _ = (generation, accel_range_g, gyro_range_dps, packets);
        Err(InvalidStateError::new_err(
            "the linked SDK lacks Band IMU decoding",
        ))
    }
    #[cfg(sdk_m5_tasks)]
    {
        let mut decoder =
            omnibci_sdk::protocol::odsp::BandImu::new(generation, accel_range_g, gyro_range_dps)
                .map_err(|e| PyValueError::new_err(e.to_string()))?;
        let mut samples = Vec::new();
        for pkt in packets {
            if let Some(sample) = decoder
                .receive(generation, &pkt)
                .map_err(|e| PyValueError::new_err(e.to_string()))?
            {
                samples.push(serde_json::json!({
                    "sequence": sample.sequence.to_string(),
                    "tick": sample.tick.to_string(),
                    "missing": sample.missing,
                    "acceleration_ug": sample.acceleration_ug,
                    "angular_velocity_mdps": sample.angular_velocity_mdps,
                }));
            }
        }
        serde_json::to_string(&samples).map_err(|e| InvalidStateError::new_err(e.to_string()))
    }
}

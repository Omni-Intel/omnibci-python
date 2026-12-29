//! CH585F + ADS1298 BLE transport used by the EMG-8CH board.
//!
//! The board deliberately stays idle after connecting. Acquisition only starts
//! after the application's START action sends `CMD_START`.
pub use super::frontend::GET_INFO as CMD_GET_INFO;
use super::{
    battery, frontend, imu,
    transport::{Command, DeliveryError, Event, EventSink, Transport},
};
use crate::session_types::Error as SessionError;
use btleplug::{
    api::{Central, CharPropFlags, Manager as _, Peripheral as _, ScanFilter, WriteType},
    platform::{Manager, Peripheral},
};
use crossbeam_channel::Receiver;
use futures::{FutureExt, StreamExt};
use omnibci_sdk::{
    protocol::{EegFrame, FrontendConfig},
    transport::{DeviceInfo, DeviceMetadata},
};
use std::{
    collections::HashMap,
    sync::{Arc, Mutex},
    thread,
    time::{Duration, Instant},
};

pub const DEVICE_NAME: &str = "EMG-8CH";
const UUID_RESP: &str = "0000ffe2-0000-1000-8000-00805f9b34fb";
const UUID_CMD: &str = "0000ffe3-0000-1000-8000-00805f9b34fb";
const UUID_NOTIFY: &str = "0000ffe4-0000-1000-8000-00805f9b34fb";
const UUID_IMU: &str = "0000ffe5-0000-1000-8000-00805f9b34fb";
const CMD_GET_STATUS: u8 = 0x02;
pub const CMD_START: u8 = 0x05;
pub const CMD_STOP: u8 = 0x06;
const CMD_GET_LINK: u8 = 0x0B;
const LSB_UV: f32 = 0.047_683_716; // 2.4 V / gain 6 / (2^23 - 1)
const GATT_OPERATION_TIMEOUT: Duration = Duration::from_secs(2);

// Windows must retain a GATT session for the lifetime of the BLE connection.
#[cfg(windows)]
struct WindowsConnectionLease {
    session: windows::Devices::Bluetooth::GenericAttributeProfile::GattSession,
    _device: windows::Devices::Bluetooth::BluetoothLEDevice,
}

#[cfg(windows)]
impl WindowsConnectionLease {
    async fn acquire(peripheral: &Peripheral) -> Result<Self, String> {
        use windows::Devices::Bluetooth::{
            BluetoothLEDevice, GenericAttributeProfile::GattSession,
        };
        let address = u64::from_str_radix(&peripheral.address().to_string().replace(':', ""), 16)
            .map_err(|error| format!("无效蓝牙地址：{error}"))?;
        let device = BluetoothLEDevice::FromBluetoothAddressAsync(address)
            .map_err(|error| error.to_string())?
            .await
            .map_err(|error| error.to_string())?;
        let id = device
            .BluetoothDeviceId()
            .map_err(|error| error.to_string())?;
        let session = GattSession::FromDeviceIdAsync(&id)
            .map_err(|error| error.to_string())?
            .await
            .map_err(|error| error.to_string())?;
        if !session
            .CanMaintainConnection()
            .map_err(|error| error.to_string())?
        {
            return Err("Windows不支持保持此GATT连接".into());
        }
        session
            .SetMaintainConnection(true)
            .map_err(|error| error.to_string())?;
        Ok(Self {
            session,
            _device: device,
        })
    }
}

#[cfg(windows)]
impl Drop for WindowsConnectionLease {
    fn drop(&mut self) {
        let _ = self.session.SetMaintainConnection(false);
        let _ = self.session.Close();
        let _ = self._device.Close();
    }
}

async fn cancel_notification_task(task: &mut Option<tokio::task::JoinHandle<()>>) {
    if let Some(task) = task.take() {
        task.abort();
        let _ = task.await;
    }
}

async fn subscribe_imu(peripheral: &Peripheral) -> Result<(), String> {
    let imu_notify = peripheral
        .characteristics()
        .into_iter()
        .find(|c| c.uuid.to_string() == UUID_IMU && c.properties.contains(CharPropFlags::NOTIFY))
        .ok_or_else(|| "当前板端固件未提供 FFE5 六轴数据".to_owned())?;
    tokio::time::timeout(GATT_OPERATION_TIMEOUT, peripheral.subscribe(&imu_notify))
        .await
        .map_err(|_| "订阅 FFE5 超时".to_owned())?
        .map_err(|error| format!("订阅 FFE5 失败：{error}"))
}

async fn close_connection(peripheral: &Peripheral) {
    let _ = transact(peripheral, &[CMD_STOP]).await;
    if let Some(imu_notify) = peripheral
        .characteristics()
        .into_iter()
        .find(|c| c.uuid.to_string() == UUID_IMU)
    {
        let _ =
            tokio::time::timeout(GATT_OPERATION_TIMEOUT, peripheral.unsubscribe(&imu_notify)).await;
    }
    if let Some(notify) = peripheral
        .characteristics()
        .into_iter()
        .find(|c| c.uuid.to_string() == UUID_NOTIFY)
    {
        let _ = tokio::time::timeout(GATT_OPERATION_TIMEOUT, peripheral.unsubscribe(&notify)).await;
    }
    let _ = tokio::time::timeout(GATT_OPERATION_TIMEOUT, peripheral.disconnect()).await;
}

#[derive(Default, Clone)]
pub struct MixedV10Decoder {
    last_wire_sequence: Option<u8>,
    last_sequence: Option<u32>,
}

impl MixedV10Decoder {
    fn expand_sequence(&mut self, wire: u8) -> u32 {
        let sequence = match (self.last_wire_sequence, self.last_sequence) {
            (Some(previous), Some(absolute)) => {
                absolute.wrapping_add(u32::from(wire.wrapping_sub(previous)))
            }
            _ => u32::from(wire),
        };
        self.last_wire_sequence = Some(wire);
        self.last_sequence = Some(sequence);
        sequence
    }

    fn raw_sample(bytes: &[u8]) -> Option<[i32; 8]> {
        if bytes.len() < 24 {
            return None;
        }
        Some(std::array::from_fn(|channel| {
            let offset = channel * 3;
            let value = (i32::from(bytes[offset]))
                | (i32::from(bytes[offset + 1]) << 8)
                | (i32::from(bytes[offset + 2]) << 16);
            if value & 0x80_0000 != 0 {
                value - (1 << 24)
            } else {
                value
            }
        }))
    }

    fn frame(&mut self, wire_sequence: u8, raw: [i32; 8]) -> EegFrame {
        EegFrame {
            sequence: self.expand_sequence(wire_sequence),
            values_uv: raw.iter().map(|value| *value as f32 * LSB_UV).collect(),
            raw_counts: Some(raw.to_vec()),
            valid: true,
            mode: 0,
            status: Vec::new(),
            source_timestamp_ms: None,
            source_timestamp_us: None,
            triggers: Vec::new(),
        }
    }

    /// Decode the firmware-v10 mixed raw/int12 notification losslessly.
    pub fn decode(&mut self, packet: &[u8]) -> Result<Vec<EegFrame>, String> {
        let mut staged = self.clone();
        let frames = staged.decode_checked(packet)?;
        *self = staged;
        Ok(frames)
    }

    fn decode_checked(&mut self, packet: &[u8]) -> Result<Vec<EegFrame>, String> {
        if packet.len() < 30 || packet[..2] != [0xA5, 0x5E] {
            return Err("不是 EMG v10 数据包".into());
        }
        let start = packet[2];
        let count = packet[3] as usize;
        if !(1..=18).contains(&count) {
            return Err(format!("非法帧数：{count}"));
        }
        let raw_map = u16::from_le_bytes([packet[4], packet[5]]);
        let mut position = 6;
        let mut previous =
            Self::raw_sample(&packet[position..]).ok_or_else(|| "关键帧不完整".to_owned())?;
        position += 24;
        let mut frames = Vec::with_capacity(count);
        frames.push(self.frame(start, previous));
        for index in 1..count {
            let final_unmapped_raw =
                count == 18 && index == 17 && packet.len().saturating_sub(position) == 24;
            let mapped_raw = index <= 16 && raw_map & (1_u16 << (index - 1)) != 0;
            let current = if mapped_raw || final_unmapped_raw {
                let raw = Self::raw_sample(packet.get(position..).unwrap_or_default())
                    .ok_or_else(|| format!("第 {} 帧原始数据不完整", index + 1))?;
                position += 24;
                raw
            } else {
                let delta = packet
                    .get(position..position + 12)
                    .ok_or_else(|| format!("第 {} 帧差分数据不完整", index + 1))?;
                position += 12;
                let mut raw = [0_i32; 8];
                for pair in 0..4 {
                    let offset = pair * 3;
                    let mut d0 =
                        i32::from(delta[offset]) | ((i32::from(delta[offset + 1] & 0x0F)) << 8);
                    let mut d1 = i32::from((delta[offset + 1] >> 4) & 0x0F)
                        | (i32::from(delta[offset + 2]) << 4);
                    if d0 & 0x800 != 0 {
                        d0 -= 1 << 12;
                    }
                    if d1 & 0x800 != 0 {
                        d1 -= 1 << 12;
                    }
                    raw[pair * 2] = previous[pair * 2] + d0;
                    raw[pair * 2 + 1] = previous[pair * 2 + 1] + d1;
                }
                if raw.iter().any(|v| !(-8_388_608..=8_388_607).contains(v)) {
                    return Err("EMG 差分还原超出 24 位范围".into());
                }
                raw
            };
            frames.push(self.frame(start.wrapping_add(index as u8), current));
            previous = current;
        }
        if position != packet.len() {
            return Err(format!(
                "数据包长度不匹配：已解码 {position}，实际 {}",
                packet.len()
            ));
        }
        Ok(frames)
    }
}

struct Notifier {
    decoder: Arc<Mutex<MixedV10Decoder>>,
    drain: tokio::sync::mpsc::UnboundedSender<tokio::sync::oneshot::Sender<()>>,
}

fn process_notification(
    decoder: &Mutex<MixedV10Decoder>,
    tx: &EventSink,
    decode_errors: &mut u64,
    notification: btleplug::api::ValueNotification,
) {
    let uuid = notification.uuid.to_string();
    if uuid == UUID_IMU {
        if let Some(sample) = imu::RawSample::parse(&notification.value) {
            let _ = tx.send(Event::EmgImuSample {
                sample,
                received_at: Instant::now(),
            });
        }
        return;
    }
    if uuid != UUID_NOTIFY {
        return;
    }
    match decoder.lock().unwrap().decode(&notification.value) {
        Ok(frames) => {
            let _ = tx.send(Event::Frames(frames));
        }
        Err(error) => {
            *decode_errors += 1;
            if *decode_errors == 1 || (*decode_errors).is_multiple_of(100) {
                let count = *decode_errors;
                let _ = tx.send(Event::Info(format!(
                    "EMG 数据包已丢弃（累计 {count}）：{error}"
                )));
            }
        }
    }
}

async fn drain_in_flight<S, H>(notifications: &mut S, mut handle: H)
where
    S: futures::Stream + Unpin,
    H: FnMut(S::Item),
{
    let deadline = tokio::time::Instant::now() + Duration::from_secs(1);
    let mut quiet_since = tokio::time::Instant::now();
    loop {
        match notifications.next().now_or_never() {
            Some(Some(notification)) => {
                handle(notification);
                quiet_since = tokio::time::Instant::now();
            }
            Some(None) => break,
            None => {
                if tokio::time::Instant::now() >= deadline
                    || quiet_since.elapsed() >= Duration::from_millis(100)
                {
                    break;
                }
                tokio::time::sleep(Duration::from_millis(10)).await;
            }
        }
    }
}

async fn transact(peripheral: &Peripheral, request: &[u8]) -> Result<Vec<u8>, String> {
    let reply = transact_raw(peripheral, request).await?;
    if reply[0] != 0 {
        return Err(format!(
            "板端拒绝命令 0x{:02X}，错误码 0x{:02X}",
            request[0], reply[0]
        ));
    }
    Ok(reply)
}

async fn transact_raw(peripheral: &Peripheral, request: &[u8]) -> Result<Vec<u8>, String> {
    let characteristics = peripheral.characteristics();
    let command = characteristics
        .iter()
        .find(|c| c.uuid.to_string() == UUID_CMD)
        .ok_or_else(|| "找不到 FFE3 命令特征".to_owned())?;
    let response = characteristics
        .iter()
        .find(|c| c.uuid.to_string() == UUID_RESP)
        .ok_or_else(|| "找不到 FFE2 响应特征".to_owned())?;
    let write_type = if command.properties.contains(CharPropFlags::WRITE) {
        WriteType::WithResponse
    } else {
        WriteType::WithoutResponse
    };
    tokio::time::timeout(
        GATT_OPERATION_TIMEOUT,
        peripheral.write(command, request, write_type),
    )
    .await
    .map_err(|_| format!("命令 0x{:02X} 写入超时", request[0]))?
    .map_err(|error| format!("命令写入失败：{error}"))?;
    tokio::time::sleep(Duration::from_millis(25)).await;
    let reply = tokio::time::timeout(GATT_OPERATION_TIMEOUT, peripheral.read(response))
        .await
        .map_err(|_| format!("命令 0x{:02X} 响应超时", request[0]))?
        .map_err(|error| format!("命令响应读取失败：{error}"))?;
    if reply.len() < 2 || reply[1] != request[0] {
        return Err("命令响应格式或回显错误".into());
    }
    Ok(reply)
}

pub(crate) fn mapped_request(data: &[u8]) -> Option<Vec<u8>> {
    match data {
        b"b" => Some(vec![CMD_START]),
        b"s" => Some(vec![CMD_STOP]),
        b"c" | b"h" | [0xA9, 0] => None,
        _ => Some(data.to_vec()),
    }
}

fn sample_rate_from_ads_code(code: u8) -> Option<usize> {
    Some(match code {
        0x00 => 32_000,
        0x01 => 16_000,
        0x02 => 8_000,
        0x03 => 4_000,
        0x04 => 2_000,
        0x05 => 1_000,
        0x06 => 500,
        0x07 => 250,
        _ => return None,
    })
}

pub fn metadata_from_info(reply: &[u8]) -> Option<(DeviceMetadata, usize)> {
    let data = reply.get(2..)?;
    if data.len() < 8 {
        return None;
    }
    let sample_rate_hz = sample_rate_from_ads_code(data[5])?;
    Some((
        DeviceMetadata {
            firmware: format!("{}.{}.{}", data[1], data[2], data[3]),
            hardware: format!("CH585F + ADS1298 (ID 0x{:02X})", data[7]),
            protocol: format!("EMG BLE v{} / 8ch / {sample_rate_hz} Hz", data[0]),
            ..DeviceMetadata::default()
        },
        sample_rate_hz,
    ))
}

async fn read_frontend_config(peripheral: &Peripheral) -> Result<FrontendConfig, String> {
    let info = transact(peripheral, &[CMD_GET_INFO]).await?;
    let diag = transact(peripheral, &[frontend::GET_DIAG]).await?;
    let mask = transact(peripheral, &[frontend::GET_CHANNEL_MASK]).await?;
    let rld = transact(peripheral, &[frontend::GET_RLD]).await?;
    frontend::decode_readback(&info, &diag, &mask, &rld)
}

pub(crate) fn format_diagnostics(
    status: &[u8],
    diag: &[u8],
    link: &[u8],
) -> Result<String, String> {
    let status = status.get(2..).ok_or("GET_STATUS 响应过短")?;
    let diag = diag.get(2..).ok_or("GET_DIAG 响应过短")?;
    let link = link.get(2..).ok_or("GET_LINK 响应过短")?;
    if status.len() < 18 || diag.len() < 18 || link.len() < 17 {
        return Err("EMG 诊断响应长度不足".into());
    }
    let reset_cause = match link.get(17).copied() {
        Some(0) => "0x00 软件复位",
        Some(1) => "0x01 真正上电/掉电复位",
        Some(2) => "0x02 看门狗超时复位",
        Some(3) => "0x03 外部 RST 引脚复位",
        Some(5) => "0x05 休眠唤醒全局复位",
        Some(_) => "未知复位原因",
        None => "旧固件未上报",
    };
    Ok(format!(
        "ADS 初始化={}，运行={}，ID=0x{:02X}，每通知帧数={}，MTU={}\n采集帧={}，成功通知={}，板端丢帧={}\n输入模式={}，ADS 状态={:02X} {:02X} {:02X}，DRDY={}，漏读={}，异常状态={}，读失败={}\nBLE 间隔={:.2} ms，通知状态=0x{:02X}，队列深度={}，通知尝试={}，暂忙重试={}，GATT 失败={}，当前批帧数={}\n最近复位原因={}",
        status[0] as i8,
        status[1] & 0x02 != 0,
        status[2],
        status[3],
        u16::from_le_bytes(status[4..6].try_into().unwrap()),
        u32::from_le_bytes(status[6..10].try_into().unwrap()),
        u32::from_le_bytes(status[10..14].try_into().unwrap()),
        u32::from_le_bytes(status[14..18].try_into().unwrap()),
        diag[0],
        diag[1],
        diag[2],
        diag[3],
        u32::from_le_bytes(diag[4..8].try_into().unwrap()),
        u32::from_le_bytes(diag[8..12].try_into().unwrap()),
        u32::from_le_bytes(diag[12..16].try_into().unwrap()),
        u16::from_le_bytes(diag[16..18].try_into().unwrap()),
        f32::from(u16::from_le_bytes(link[0..2].try_into().unwrap())) * 1.25,
        link[2],
        link[3],
        u32::from_le_bytes(link[4..8].try_into().unwrap()),
        u32::from_le_bytes(link[8..12].try_into().unwrap()),
        u32::from_le_bytes(link[12..16].try_into().unwrap()),
        link[16],
        reset_cause,
    ))
}

/// Discover advertising `EMG-8CH` BLE peripherals within `timeout`.
pub fn discover_ble(timeout: Duration) -> Result<Vec<DeviceInfo>, SessionError> {
    if timeout.is_zero() {
        return Err(SessionError::Timeout);
    }
    let deadline = Instant::now()
        .checked_add(timeout)
        .ok_or(SessionError::Timeout)?;
    let transport = spawn_ble();
    let _ = transport.command.send(Command::Scan);
    let result = loop {
        let remaining = deadline.saturating_duration_since(Instant::now());
        if remaining.is_zero() {
            break Err(SessionError::Timeout);
        }
        match transport.events.recv_timeout(remaining) {
            Ok(Event::Devices(devices)) => break Ok(devices),
            Ok(Event::Error(message)) => break Err(SessionError::Transport(message)),
            Ok(_) => {}
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => break Err(SessionError::Timeout),
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => {
                break Err(SessionError::Disconnected);
            }
        }
    };
    let _ = transport.command.send(Command::Shutdown);
    result
}

pub fn spawn_ble() -> Transport {
    let (command, commands) = crossbeam_channel::unbounded();
    let (events_tx, events) = crossbeam_channel::unbounded();
    let sink =
        EventSink::new(move |event| events_tx.send(event).map_err(|_| DeliveryError::Closed));
    let _ = spawn_ble_into(commands, sink);
    Transport { command, events }
}

#[derive(Debug)]
enum ScanAction {
    Ignore,
    Unsupported,
    Defer(Command),
    Shutdown,
}

fn classify_scan_command<C: TryInto<Command>>(raw_command: C) -> ScanAction {
    match raw_command.try_into() {
        Ok(Command::Scan) => ScanAction::Ignore,
        Ok(Command::Shutdown) => ScanAction::Shutdown,
        Ok(other) => ScanAction::Defer(other),
        Err(_) => ScanAction::Unsupported,
    }
}

pub fn spawn_ble_into<C>(commands: Receiver<C>, events_tx: EventSink) -> thread::JoinHandle<()>
where
    C: TryInto<Command> + Send + 'static,
{
    thread::Builder::new()
        .name("emg-ch585-ble".into())
        .spawn(move || {
            let runtime = match tokio::runtime::Runtime::new() {
                Ok(runtime) => runtime,
                Err(error) => {
                    let _ = events_tx.send(Event::Error(error.to_string()));
                    return;
                }
            };
            runtime.block_on(async move {
                let manager = match Manager::new().await {
                    Ok(manager) => manager,
                    Err(error) => {
                        let _ = events_tx.send(Event::Error(format!("BLE 初始化失败：{error}")));
                        return;
                    }
                };
                let Some(adapter) = manager.adapters().await.ok().and_then(|mut a| a.pop()) else {
                    let _ = events_tx.send(Event::Error("未找到蓝牙适配器".into()));
                    return;
                };
                let mut known: HashMap<String, Peripheral> = HashMap::new();
                let mut connected: Option<Peripheral> = None;
                let mut battery_supported = false;
                let mut imu_subscribed = false;
                let mut notification_task: Option<tokio::task::JoinHandle<()>> = None;
                let mut notifier: Option<Notifier> = None;
                #[cfg(windows)]
                let mut connection_lease: Option<WindowsConnectionLease> = None;
                let mut pending_commands: std::collections::VecDeque<Command> =
                    std::collections::VecDeque::new();
                loop {
                    loop {
                        let next = if let Some(cmd) = pending_commands.pop_front() {
                            Some(cmd)
                        } else {
                            match commands.try_recv() {
                                Ok(raw_command) => match raw_command.try_into() {
                                    Ok(cmd) => Some(cmd),
                                    Err(_) => {
                                        let _ =
                                            events_tx.send(Event::Error("EMG 不支持此操作".into()));
                                        continue;
                                    }
                                },
                                Err(crossbeam_channel::TryRecvError::Empty) => None,
                                Err(crossbeam_channel::TryRecvError::Disconnected) => {
                                    cancel_notification_task(&mut notification_task).await;
                                    if let Some(peripheral) = connected.take() {
                                        close_connection(&peripheral).await;
                                    }
                                    #[cfg(windows)]
                                    {
                                        connection_lease.take();
                                    }
                                    return;
                                }
                            }
                        };
                        let Some(command) = next else {
                            break;
                        };
                        match command {
                            Command::Scan => {
                                if let Err(error) = adapter.start_scan(ScanFilter::default()).await
                                {
                                    let _ = events_tx
                                        .send(Event::Error(format!("BLE 扫描失败：{error}")));
                                    continue;
                                }
                                let deadline =
                                    tokio::time::Instant::now() + Duration::from_secs(3);
                                while tokio::time::Instant::now() < deadline {
                                    match commands.try_recv() {
                                        Ok(raw_command) => match classify_scan_command(raw_command)
                                        {
                                            ScanAction::Shutdown => {
                                                let _ = adapter.stop_scan().await;
                                                cancel_notification_task(&mut notification_task)
                                                    .await;
                                                if let Some(peripheral) = connected.take() {
                                                    close_connection(&peripheral).await;
                                                }
                                                #[cfg(windows)]
                                                {
                                                    connection_lease.take();
                                                }
                                                return;
                                            }
                                            ScanAction::Ignore => {}
                                            ScanAction::Unsupported => {
                                                let _ = events_tx
                                                    .send(Event::Error("EMG 不支持此操作".into()));
                                            }
                                            ScanAction::Defer(other) => {
                                                pending_commands.push_back(other);
                                            }
                                        },
                                        Err(crossbeam_channel::TryRecvError::Empty) => {}
                                        Err(crossbeam_channel::TryRecvError::Disconnected) => {
                                            let _ = adapter.stop_scan().await;
                                            cancel_notification_task(&mut notification_task).await;
                                            if let Some(peripheral) = connected.take() {
                                                close_connection(&peripheral).await;
                                            }
                                            #[cfg(windows)]
                                            {
                                                connection_lease.take();
                                            }
                                            return;
                                        }
                                    }
                                    tokio::time::sleep(Duration::from_millis(20)).await;
                                }
                                let _ = adapter.stop_scan().await;
                                known.clear();
                                let mut devices = Vec::new();
                                for peripheral in adapter.peripherals().await.unwrap_or_default() {
                                    let properties = peripheral.properties().await.ok().flatten();
                                    let name = properties
                                        .as_ref()
                                        .and_then(|p| p.local_name.clone())
                                        .unwrap_or_default();
                                    if !name.contains(DEVICE_NAME) {
                                        continue;
                                    }
                                    let key = format!("{:?}", peripheral.id());
                                    let address = properties
                                        .as_ref()
                                        .map(|p| p.address.to_string())
                                        .unwrap_or_else(|| key.clone());
                                    let rssi_dbm = properties.as_ref().and_then(|p| p.rssi);
                                    known.insert(key.clone(), peripheral);
                                    devices.push(DeviceInfo {
                                        key,
                                        name,
                                        address,
                                        rssi_dbm,
                                    });
                                }
                                devices.sort_by(|a, b| a.name.cmp(&b.name));
                                let _ = events_tx.send(Event::Devices(devices));
                            }
                            Command::Connect(key) => {
                                battery_supported = false;
                                imu_subscribed = false;
                                let Some(peripheral) = known.get(&key).cloned() else {
                                    let _ = events_tx
                                        .send(Event::Error("所选 EMG 设备已失效，请重新扫描".into()));
                                    continue;
                                };
                                cancel_notification_task(&mut notification_task).await;
                                if let Some(old) = connected.take() {
                                    close_connection(&old).await;
                                }
                                #[cfg(windows)]
                                {
                                    connection_lease.take();
                                }
                                if let Err(error) = peripheral.connect().await {
                                    let _ = events_tx
                                        .send(Event::Error(format!("EMG BLE 连接失败：{error}")));
                                    continue;
                                }
                                #[cfg(windows)]
                                let lease = match tokio::time::timeout(
                                    GATT_OPERATION_TIMEOUT,
                                    WindowsConnectionLease::acquire(&peripheral),
                                )
                                .await
                                {
                                    Ok(Ok(lease)) => lease,
                                    result => {
                                        let error = match result {
                                            Ok(Err(error)) => error,
                                            Err(_) => "GATT会话保持超时".into(),
                                            Ok(Ok(_)) => unreachable!(),
                                        };
                                        let _ = events_tx.send(Event::Error(format!(
                                            "保持Windows BLE会话失败：{error}"
                                        )));
                                        let _ = peripheral.disconnect().await;
                                        continue;
                                    }
                                };
                                if let Err(error) = peripheral.discover_services().await {
                                    let _ = events_tx
                                        .send(Event::Error(format!("发现 GATT 服务失败：{error}")));
                                    let _ = peripheral.disconnect().await;
                                    continue;
                                }
                                if let Err(error) = transact(&peripheral, &[CMD_STOP]).await {
                                    let _ = events_tx
                                        .send(Event::Error(format!("连接后停止采集失败：{error}")));
                                    let _ = peripheral.disconnect().await;
                                    continue;
                                }
                                let device_info = transact(&peripheral, &[CMD_GET_INFO])
                                    .await
                                    .ok()
                                    .and_then(|info| metadata_from_info(&info));
                                battery_supported =
                                    device_info.as_ref().is_some_and(|(metadata, _)| {
                                        battery::firmware_supported(&metadata.firmware)
                                    });
                                let frontend = read_frontend_config(&peripheral).await;
                                let notify = peripheral.characteristics().into_iter().find(|c| {
                                    c.uuid.to_string() == UUID_NOTIFY
                                        && c.properties.contains(CharPropFlags::NOTIFY)
                                });
                                let Some(notify) = notify else {
                                    let _ = events_tx
                                        .send(Event::Error("找不到 FFE4 数据通知特征".into()));
                                    let _ = peripheral.disconnect().await;
                                    continue;
                                };
                                if let Err(error) = peripheral.subscribe(&notify).await {
                                    let _ = events_tx
                                        .send(Event::Error(format!("订阅 EMG 数据失败：{error}")));
                                    let _ = peripheral.disconnect().await;
                                    continue;
                                }
                                match peripheral.notifications().await {
                                    Ok(mut notifications) => {
                                        let tx = events_tx.clone();
                                        let decoder =
                                            Arc::new(Mutex::new(MixedV10Decoder::default()));
                                        let task_decoder = decoder.clone();
                                        let (drain, mut drain_requests) =
                                            tokio::sync::mpsc::unbounded_channel();
                                        notifier = Some(Notifier { decoder, drain });
                                        notification_task = Some(tokio::spawn(async move {
                                            let mut decode_errors = 0_u64;
                                            let mut pending_drain: Option<
                                                tokio::sync::oneshot::Sender<()>,
                                            > = None;
                                            loop {
                                                tokio::select! {
                                                    notification = notifications.next() => {
                                                        let Some(notification) = notification else { break };
                                                        process_notification(
                                                            &task_decoder,
                                                            &tx,
                                                            &mut decode_errors,
                                                            notification,
                                                        );
                                                    }
                                                    request = drain_requests.recv() => {
                                                        let Some(request) = request else { break };
                                                        pending_drain = Some(request);
                                                    }
                                                }
                                                if let Some(done) = pending_drain.take() {
                                                    drain_in_flight(
                                                        &mut notifications,
                                                        |notification| {
                                                            process_notification(
                                                                &task_decoder,
                                                                &tx,
                                                                &mut decode_errors,
                                                                notification,
                                                            )
                                                        },
                                                    )
                                                    .await;
                                                    let _ = done.send(());
                                                }
                                            }
                                            let _ = tx.send(Event::Info(
                                                "EMG BLE 通知流已结束，数据采集已中断".into(),
                                            ));
                                            let _ = tx.send(Event::Disconnected);
                                        }));
                                        #[cfg(windows)]
                                        {
                                            connection_lease = Some(lease);
                                        }
                                        connected = Some(peripheral);
                                        let _ = events_tx.send(Event::Info(
                                            "EMG BLE会话管理v14：单通知任务，显式清理旧连接".into(),
                                        ));
                                        let _ = events_tx.send(Event::Connected(key));
                                        if let Some((metadata, sample_rate_hz)) = device_info {
                                            let _ =
                                                events_tx.send(Event::SampleRate(sample_rate_hz));
                                            let _ = events_tx.send(Event::DeviceMetadata(metadata));
                                        }
                                        match frontend {
                                            Ok(config) => {
                                                let _ =
                                                    events_tx.send(Event::FrontendConfig(config));
                                            }
                                            Err(error) => {
                                                let _ = events_tx.send(Event::Error(format!(
                                                    "读取 EMG 板端配置失败：{error}"
                                                )));
                                            }
                                        }
                                    }
                                    Err(error) => {
                                        let _ = events_tx.send(Event::Error(format!(
                                            "打开 EMG 通知流失败：{error}"
                                        )));
                                        let _ = peripheral.disconnect().await;
                                    }
                                }
                            }
                            Command::Write(data) => {
                                if let (Some(peripheral), Some(request)) =
                                    (connected.as_ref(), mapped_request(&data))
                                {
                                    if battery::is_command(&request) {
                                        let result = if battery_supported {
                                            transact_raw(peripheral, &request)
                                                .await
                                                .map_err(battery::Error::Transport)
                                                .and_then(|reply| battery::parse(&reply))
                                        } else {
                                            Err(battery::Error::Unsupported)
                                        };
                                        let _ = events_tx.send(Event::EmgBatteryStatus(result));
                                        continue;
                                    }
                                    if request == [imu::GET_MAG] {
                                        let result = transact_raw(peripheral, &request)
                                            .await
                                            .map_err(imu::Error::Transport)
                                            .and_then(|reply| imu::MagneticSample::parse(&reply));
                                        let _ = events_tx.send(Event::EmgMagneticSample {
                                            result,
                                            received_at: Instant::now(),
                                        });
                                        continue;
                                    }
                                    if imu::is_command(&request) {
                                        let result = transact_raw(peripheral, &request)
                                            .await
                                            .map_err(imu::Error::Transport)
                                            .and_then(|reply| imu::parse(&reply, request[0]));
                                        let measuring = request[0] == imu::GET_IMU
                                            && result
                                                .as_ref()
                                                .is_ok_and(|status| status.state == imu::State::On);
                                        let _ = events_tx.send(Event::EmgImuStatus {
                                            command: request[0],
                                            result,
                                        });
                                        if measuring {
                                            let stream = if imu_subscribed {
                                                Ok(())
                                            } else {
                                                subscribe_imu(peripheral).await
                                            };
                                            imu_subscribed = stream.is_ok();
                                            let _ =
                                                events_tx.send(Event::EmgImuStreamStatus(stream));
                                        }
                                        continue;
                                    }
                                    let is_start = request.first() == Some(&CMD_START);
                                    if is_start && let Some(notifier) = &notifier {
                                        *notifier.decoder.lock().unwrap() =
                                            MixedV10Decoder::default();
                                    }
                                    match transact(peripheral, &request).await {
                                        Err(error) => {
                                            if is_start {
                                                let _ = events_tx.send(Event::Started(Err(error)));
                                            } else {
                                                let _ = events_tx.send(Event::Error(error));
                                            }
                                        }
                                        Ok(_) if request.first() == Some(&frontend::SET_RLD) => {
                                            match read_frontend_config(peripheral).await {
                                                Ok(config) => {
                                                    let _ = events_tx
                                                        .send(Event::FrontendConfig(config));
                                                }
                                                Err(error) => {
                                                    let _ = events_tx.send(Event::Error(format!(
                                                        "EMG 配置写入后读回失败：{error}"
                                                    )));
                                                }
                                            }
                                        }
                                        Ok(_) => {
                                            if is_start {
                                                let _ = events_tx.send(Event::Started(Ok(())));
                                            }
                                        }
                                    }
                                }
                            }
                            Command::StopAndDrain => {
                                let result = match connected.as_ref() {
                                    Some(peripheral) => {
                                        transact(peripheral, &[CMD_STOP]).await.map(|_| ())
                                    }
                                    None => Err("EMG BLE 未连接".into()),
                                };
                                if result.is_ok()
                                    && let Some(notifier) = &notifier
                                {
                                    let (done, drained) = tokio::sync::oneshot::channel();
                                    if notifier.drain.send(done).is_ok() {
                                        let _ =
                                            tokio::time::timeout(Duration::from_secs(2), drained)
                                                .await;
                                    }
                                }
                                let _ = events_tx.send(Event::Stopped(result));
                            }
                            Command::QueryDiagnostics => {
                                let result = match connected.as_ref() {
                                    Some(peripheral) => async {
                                        let status =
                                            transact(peripheral, &[CMD_GET_STATUS]).await?;
                                        let diag =
                                            transact(peripheral, &[frontend::GET_DIAG]).await?;
                                        let link = transact(peripheral, &[CMD_GET_LINK]).await?;
                                        format_diagnostics(&status, &diag, &link)
                                    }
                                    .await,
                                    None => Err("EMG BLE 未连接".into()),
                                };
                                let _ = events_tx.send(Event::DeviceDiagnostics(result));
                            }
                            Command::Disconnect => {
                                cancel_notification_task(&mut notification_task).await;
                                if let Some(peripheral) = connected.take() {
                                    close_connection(&peripheral).await;
                                }
                                #[cfg(windows)]
                                {
                                    connection_lease.take();
                                }
                                let _ = events_tx.send(Event::Disconnected);
                            }
                            Command::Shutdown => {
                                cancel_notification_task(&mut notification_task).await;
                                if let Some(peripheral) = connected.take() {
                                    close_connection(&peripheral).await;
                                }
                                #[cfg(windows)]
                                {
                                    connection_lease.take();
                                }
                                return;
                            }
                        }
                    }
                    if let Some(peripheral) = connected.as_ref()
                        && !peripheral.is_connected().await.unwrap_or(false)
                    {
                        cancel_notification_task(&mut notification_task).await;
                        #[cfg(windows)]
                        {
                            connection_lease.take();
                        }
                        connected = None;
                        let _ = events_tx.send(Event::Disconnected);
                    }
                    tokio::time::sleep(Duration::from_millis(10)).await;
                }
            });
        })
        .expect("EMG BLE worker thread")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn pack_raw(values: [i32; 8]) -> Vec<u8> {
        values
            .into_iter()
            .flat_map(|value| {
                let bytes = value.to_le_bytes();
                [bytes[0], bytes[1], bytes[2]]
            })
            .collect()
    }

    #[test]
    fn reads_sample_rate_and_metadata_from_get_info() {
        let reply = [0x00, CMD_GET_INFO, 10, 1, 6, 8, 8, 0x06, 0, 0x92];
        let (metadata, sample_rate_hz) = metadata_from_info(&reply).unwrap();
        assert_eq!(sample_rate_hz, 500);
        assert_eq!(metadata.firmware, "1.6.8");
        assert_eq!(metadata.protocol, "EMG BLE v10 / 8ch / 500 Hz");
    }

    #[test]
    fn decodes_mixed_raw_and_signed_int12_frames() {
        let key = [1000, -1000, 50, -50, 0, 2047, -2048, 42];
        let raw = [5000, -5000, 60, -60, 1, 2, 3, 4];
        let mut packet = vec![0xA5, 0x5E, 254, 3, 0x02, 0x00];
        packet.extend(pack_raw(key));
        packet.extend([
            0x01, 0xF0, 0xFF, 0xFF, 0x07, 0x80, 0x00, 0x10, 0x00, 0xFE, 0x2F, 0x00,
        ]);
        packet.extend(pack_raw(raw));
        let frames = MixedV10Decoder::default().decode(&packet).unwrap();
        assert_eq!(frames.len(), 3);
        assert_eq!(frames[0].raw_counts.as_deref(), Some(key.as_slice()));
        assert_eq!(
            frames[1].raw_counts.as_deref(),
            Some([1001, -1001, 2097, -2098, 0, 2048, -2050, 44].as_slice())
        );
        assert_eq!(frames[2].raw_counts.as_deref(), Some(raw.as_slice()));
        assert_eq!(
            frames.iter().map(|f| f.sequence).collect::<Vec<_>>(),
            [254, 255, 256]
        );
    }

    #[test]
    fn infers_the_unrepresentable_raw_flag_for_frame_eighteen() {
        let mut packet = vec![0xA5, 0x5E, 240, 18, 0, 0];
        packet.extend(pack_raw([0; 8]));
        packet.extend([0_u8; 12 * 16]);
        packet.extend(pack_raw([50_000, -50_000, 1, 2, 3, 4, 5, 6]));
        let frames = MixedV10Decoder::default().decode(&packet).unwrap();
        assert_eq!(frames.len(), 18);
        assert_eq!(frames.last().unwrap().sequence, 257);
        assert_eq!(
            frames.last().unwrap().raw_counts.as_deref(),
            Some([50_000, -50_000, 1, 2, 3, 4, 5, 6].as_slice())
        );
    }

    #[test]
    fn duplicate_scan_during_scan_is_coalesced() {
        assert!(matches!(
            classify_scan_command(Command::Scan),
            ScanAction::Ignore
        ));
        assert!(matches!(
            classify_scan_command(Command::Connect("aabbcc".into())),
            ScanAction::Defer(Command::Connect(key)) if key == "aabbcc"
        ));
        assert!(matches!(
            classify_scan_command(Command::Shutdown),
            ScanAction::Shutdown
        ));
    }
}

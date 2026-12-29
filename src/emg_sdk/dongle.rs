//! Host-controlled CH585F USB/BLE bridge. Requires receiver USB protocol v1.
//! No host Bluetooth adapter or debugger is involved in this transport.
use super::{
    battery,
    ble::{MixedV10Decoder, format_diagnostics, mapped_request, metadata_from_info},
    frontend, imu,
    transport::{Command, DeliveryError, Event, EventSink, Transport},
};
use crossbeam_channel::Receiver;
use omnibci_sdk::protocol::{EegFrame, FrontendConfig};
use serialport::SerialPort;
use std::{
    collections::VecDeque,
    io::{Read, Write},
    thread,
    time::{Duration, Instant},
};

const HELLO: u8 = 0xF0;
const CONNECT: u8 = 0xF1;
const DISCONNECT: u8 = 0xF2;
const SUBSCRIBE_IMU: u8 = 0xF3;
const SCAN_START: u8 = 0xF5;
const SCAN_LIST: u8 = 0xF6;
const CONNECT_TARGET: u8 = 0xF7;
const GET_PEER: u8 = 0xF8;
const TARGET_CONTROL_MIN_PATCH: u8 = 14;
const IMU_PACKET: u8 = 0xD2;
const IMU_PAYLOAD_SIZE: usize = 16;
const START: u8 = 0x05;
const STOP: u8 = 0x06;

/// BLE peer address reported by an EMG Dongle (v2.1.14+).
/// `mac` follows Zephyr `bt_addr_t.val` (little-endian) byte order.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, serde::Serialize, serde::Deserialize)]
pub struct BlePeer {
    pub addr_type: u8,
    pub mac: [u8; 6],
}

impl BlePeer {
    /// Format as standard colon-separated uppercase BLE MAC (`AA:BB:CC:DD:EE:FF`).
    pub fn mac_string(&self) -> String {
        format!(
            "{:02X}:{:02X}:{:02X}:{:02X}:{:02X}:{:02X}",
            self.mac[5], self.mac[4], self.mac[3], self.mac[2], self.mac[1], self.mac[0]
        )
    }

    /// Last two MAC bytes (`EEFF`) for compact UI labels.
    pub fn short_id(&self) -> String {
        format!("{:02X}{:02X}", self.mac[1], self.mac[0])
    }

    /// Parse standard colon-separated BLE MAC (`AA:BB:CC:DD:EE:FF`) into wire order.
    pub fn parse_mac(text: &str, addr_type: u8) -> Option<Self> {
        let parts: Vec<&str> = text.trim().split(':').collect();
        if parts.len() != 6 {
            return None;
        }
        let mut mac = [0u8; 6];
        for (i, part) in parts.iter().enumerate() {
            if part.len() != 2 {
                return None;
            }
            mac[5 - i] = u8::from_str_radix(part, 16).ok()?;
        }
        Some(Self { addr_type, mac })
    }

    fn target_command(&self) -> [u8; 8] {
        [
            CONNECT_TARGET,
            self.addr_type,
            self.mac[0],
            self.mac[1],
            self.mac[2],
            self.mac[3],
            self.mac[4],
            self.mac[5],
        ]
    }
}

/// One advertising `EMG-8CH` board observed by a Dongle during `SCAN_START`/`SCAN_LIST`.
#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct ScannedBoard {
    pub peer: BlePeer,
    pub rssi_dbm: i8,
}

fn parse_scan_list_page(reply: &[u8]) -> Result<(u8, Vec<ScannedBoard>), String> {
    if reply.is_empty() || !(reply.len() - 1).is_multiple_of(8) {
        return Err(format!("Dongle 扫描列表响应长度无效：{}", reply.len()));
    }
    let total = reply[0];
    let mut boards = Vec::with_capacity((reply.len() - 1) / 8);
    for chunk in reply[1..].as_chunks::<8>().0 {
        let mut mac = [0u8; 6];
        mac.copy_from_slice(&chunk[1..7]);
        boards.push(ScannedBoard {
            peer: BlePeer {
                addr_type: chunk[0],
                mac,
            },
            rssi_dbm: chunk[7] as i8,
        });
    }
    Ok((total, boards))
}

fn parse_peer_reply(reply: &[u8]) -> Result<BlePeer, String> {
    if reply.len() != 7 {
        return Err(format!("Dongle 对端地址响应长度无效：{}", reply.len()));
    }
    let mut mac = [0u8; 6];
    mac.copy_from_slice(&reply[1..7]);
    Ok(BlePeer {
        addr_type: reply[0],
        mac,
    })
}

fn crc16(data: &[u8]) -> u16 {
    let mut crc = 0xFFFF_u16;
    for byte in data {
        crc ^= u16::from(*byte) << 8;
        for _ in 0..8 {
            crc = if crc & 0x8000 != 0 {
                (crc << 1) ^ 0x1021
            } else {
                crc << 1
            };
        }
    }
    crc
}

fn request(id: u16, payload: &[u8]) -> Vec<u8> {
    assert!(!payload.is_empty() && payload.len() <= 32);
    let mut b = vec![
        0xA5,
        0xD0,
        1,
        id as u8,
        (id >> 8) as u8,
        payload.len() as u8,
    ];
    b.extend_from_slice(payload);
    b.extend_from_slice(&crc16(&b[2..]).to_le_bytes());
    b
}

#[derive(Debug, PartialEq)]
enum Packet {
    Data(Vec<u8>),
    Imu(imu::RawSample),
    Reply {
        id: u16,
        status: u8,
        payload: Vec<u8>,
    },
}

#[derive(Default)]
struct WireDecoder {
    buffer: VecDeque<u8>,
    rejected: u64,
}

impl WireDecoder {
    fn feed(&mut self, bytes: &[u8]) {
        self.buffer.extend(bytes);
    }

    fn next(&mut self) -> Option<Packet> {
        loop {
            if self.buffer.len() < 6 {
                return None;
            }
            let b = self.buffer.make_contiguous();
            let length = if b[0] == 0xA5 && b[1] == 0x5E {
                let count = b[3];
                let map = u16::from_le_bytes([b[4], b[5]]);
                if (1..=17).contains(&count) && (u32::from(map) >> (count - 1)) == 0 {
                    Some(30 + 12 * (usize::from(count) - 1) + 12 * map.count_ones() as usize)
                } else {
                    None
                }
            } else if b[0..3] == [0xA5, 0xD1, 1] && (1..=32).contains(&b[5]) {
                Some(8 + usize::from(b[5]))
            } else if b[0..6] == [0xA5, IMU_PACKET, 1, 0, 0, IMU_PAYLOAD_SIZE as u8] {
                Some(8 + IMU_PAYLOAD_SIZE)
            } else {
                None
            };
            if let Some(length) = length.filter(|n| *n <= 244) {
                if b.len() < length {
                    return None;
                }
                let packet = if b[1] == 0x5E {
                    Some(Packet::Data(b[..length].to_vec()))
                } else if crc16(&b[2..length - 2])
                    == u16::from_le_bytes([b[length - 2], b[length - 1]])
                {
                    if b[1] == IMU_PACKET {
                        let Some(sample) = imu::RawSample::parse(&b[6..length - 2]) else {
                            self.buffer.drain(..length);
                            self.rejected += length as u64;
                            continue;
                        };
                        Some(Packet::Imu(sample))
                    } else {
                        Some(Packet::Reply {
                            id: u16::from_le_bytes([b[3], b[4]]),
                            status: b[6],
                            payload: b[7..length - 2].to_vec(),
                        })
                    }
                } else {
                    None
                };
                if let Some(packet) = packet {
                    self.buffer.drain(..length);
                    return Some(packet);
                }
            }
            self.buffer.pop_front();
            self.rejected += 1;
        }
    }
}

trait LinkIo: Read + Write + Send {
    fn dtr(&mut self, enabled: bool) -> Result<(), String>;
}
struct SerialIo(Box<dyn SerialPort>);
impl Read for SerialIo {
    fn read(&mut self, bytes: &mut [u8]) -> std::io::Result<usize> {
        self.0.read(bytes)
    }
}
impl Write for SerialIo {
    fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
        self.0.write(bytes)
    }
    fn flush(&mut self) -> std::io::Result<()> {
        self.0.flush()
    }
}
impl LinkIo for SerialIo {
    fn dtr(&mut self, enabled: bool) -> Result<(), String> {
        self.0
            .write_data_terminal_ready(enabled)
            .map_err(|e| e.to_string())
    }
}

struct Link {
    port: Box<dyn LinkIo>,
    wire: WireDecoder,
    decoder: MixedV10Decoder,
    next_id: u16,
    epoch: Option<u32>,
    events: EventSink,
    streaming: bool,
    starting: bool,
    staged: Vec<EegFrame>,
    last_data: Option<Instant>,
    max_gap_ms: f64,
    reads: u64,
    closing: bool,
    usb_version: String,
    battery_supported: bool,
    imu_preview_supported: bool,
    magnetic_supported: bool,
}

impl Drop for Link {
    fn drop(&mut self) {
        let _ = self.port.dtr(false);
    }
}

impl Link {
    fn event(&self, event: Event) -> Result<(), String> {
        self.events
            .send(event)
            .map_err(|e| format!("上位机接收队列不可用：{e}"))
    }

    fn read(&mut self) -> Result<Vec<Packet>, String> {
        let mut bytes = [0; 4096];
        match self.port.read(&mut bytes) {
            Ok(n) => self.wire.feed(&bytes[..n]),
            Err(e)
                if matches!(
                    e.kind(),
                    std::io::ErrorKind::TimedOut | std::io::ErrorKind::WouldBlock
                ) => {}
            Err(e) => return Err(format!("Dongle USB 读取失败：{e}")),
        }
        let mut replies = Vec::new();
        let mut got_data = false;
        while let Some(packet) = self.wire.next() {
            match packet {
                Packet::Data(data) if self.streaming || self.starting => {
                    let frames = self.decoder.decode(&data)?;
                    got_data = true;
                    if self.starting {
                        if self.staged.len() + frames.len() > 4000 {
                            return Err("START 确认前数据过多".into());
                        }
                        self.staged.extend(frames);
                    } else {
                        self.event(Event::Frames(frames))?;
                    }
                }
                Packet::Data(_) => {}
                Packet::Imu(sample) => {
                    let _ = self.events.send(Event::EmgImuSample {
                        sample,
                        received_at: Instant::now(),
                    });
                }
                Packet::Reply {
                    id: 0, status: 7, ..
                } if !self.closing && self.epoch.is_some() => {
                    return Err("Dongle 与采集板的 BLE 连接已断开".into());
                }
                p => replies.push(p),
            }
        }
        if got_data {
            let now = Instant::now();
            if let Some(last) = self.last_data {
                self.max_gap_ms = self
                    .max_gap_ms
                    .max(now.duration_since(last).as_secs_f64() * 1000.0);
            }
            self.last_data = Some(now);
            self.reads += 1;
        }
        Ok(replies)
    }

    fn transact(&mut self, payload: &[u8]) -> Result<Vec<u8>, String> {
        self.transact_inner(payload, false)
            .map_err(|error| error.to_string())
    }

    fn transact_inner(
        &mut self,
        payload: &[u8],
        allow_board_rejection: bool,
    ) -> Result<Vec<u8>, imu::Error> {
        self.next_id = self.next_id.wrapping_add(1).max(1);
        let id = self.next_id;
        self.port
            .write_all(&request(id, payload))
            .map_err(|e| imu::Error::Transport(format!("Dongle USB 写入失败：{e}")))?;
        let deadline = Instant::now() + Duration::from_secs(5);
        while Instant::now() < deadline {
            for packet in self.read().map_err(imu::Error::Transport)? {
                if let Packet::Reply {
                    id: response_id,
                    status,
                    payload: response,
                } = packet
                {
                    if response_id != id {
                        continue;
                    }
                    if status != 0 {
                        if payload == [STOP] && status == 8 && response.len() == 8 {
                            let expected = u32::from_le_bytes(response[..4].try_into().unwrap());
                            let written = u32::from_le_bytes(response[4..].try_into().unwrap());
                            self.streaming = false;
                            return Err(imu::Error::Transport(format!(
                                "肌电已停采，板端应发 {expected} 点，Dongle 写入 USB {written} 点，差额 {} 点。请重连后再采集。",
                                i64::from(expected) - i64::from(written)
                            )));
                        }
                        if allow_board_rejection && status == 6 {
                            return Err(imu::Error::Unsupported);
                        }
                        return Err(imu::Error::Transport(format!(
                            "Dongle 命令 0x{:02X} 失败（状态 {status}）",
                            payload[0]
                        )));
                    }
                    if payload[0] < 0xF0
                        && (response.len() != 20
                            || response[1] != payload[0]
                            || (!allow_board_rejection && response[0] != 0))
                    {
                        return Err(imu::Error::Transport(format!(
                            "板端命令 0x{:02X} 未确认：{response:02X?}",
                            payload[0]
                        )));
                    }
                    return Ok(response);
                }
            }
        }
        Err(imu::Error::Transport(
            "Dongle 响应超时。请确认已烧录 USB 控制版 v2.1.x；v2.0.18 不支持上位机控制".into(),
        ))
    }

    fn hello_info(&mut self) -> Result<[u8; 9], String> {
        let info = self.transact(&[HELLO])?;
        if info.len() != 9 || info[..2] != [2, 1] || info[3] > 1 {
            return Err("不支持的 Dongle USB 控制版本".into());
        }
        let epoch = u32::from_le_bytes(info[4..8].try_into().unwrap());
        if self.epoch.is_some_and(|old| old != epoch) {
            return Err("Dongle BLE 会话已变化，请重新连接".into());
        }
        Ok(info.try_into().unwrap())
    }

    fn hello(&mut self) -> Result<bool, String> {
        Ok(self.hello_info()?[3] == 1)
    }

    fn subscribe_imu(&mut self) -> Result<(), String> {
        if !self.imu_preview_supported {
            return Err("六轴预览需要 Dongle USB 控制固件 2.1.3 或更新版本".into());
        }
        match self.transact_inner(&[SUBSCRIBE_IMU], true) {
            Ok(reply) if reply.is_empty() => Ok(()),
            Ok(_) => Err("Dongle 六轴订阅响应格式无效".into()),
            Err(imu::Error::Unsupported) => Err("采集板未提供 FFE5 六轴数据".into()),
            Err(error) => Err(format!("Dongle 六轴订阅失败：{error}")),
        }
    }

    fn frontend(&mut self) -> Result<FrontendConfig, String> {
        let info = self.transact(&[frontend::GET_INFO])?;
        let diag = self.transact(&[frontend::GET_DIAG])?;
        let mask = self.transact(&[frontend::GET_CHANNEL_MASK])?;
        let rld = self.transact(&[frontend::GET_RLD])?;
        frontend::decode_readback(&info, &diag, &mask, &rld)
    }

    fn start(&mut self) -> Result<(), String> {
        self.decoder = MixedV10Decoder::default();
        self.last_data = None;
        self.max_gap_ms = 0.0;
        self.reads = 0;
        self.staged.clear();
        self.starting = true;
        let result = self.transact(&[START]).map(|_| ());
        self.starting = false;
        self.event(Event::Started(result.clone()))?;
        result?;
        self.streaming = true;
        if !self.staged.is_empty() {
            let frames = std::mem::take(&mut self.staged);
            self.event(Event::Frames(frames))?;
        }
        Ok(())
    }

    fn stop(&mut self) -> Result<(), String> {
        self.transact(&[STOP])?;
        let deadline = Instant::now() + Duration::from_secs(1);
        let mut quiet = Instant::now();
        let mut reads = self.reads;
        while Instant::now() < deadline && quiet.elapsed() < Duration::from_millis(100) {
            self.read()?;
            if self.reads != reads {
                reads = self.reads;
                quiet = Instant::now();
            }
        }
        if quiet.elapsed() < Duration::from_millis(100) {
            return Err("STOP 后仍持续收到数据，未确认排空".into());
        }
        self.streaming = false;
        Ok(())
    }

    fn read_magnetic(&mut self) -> Result<imu::MagneticSample, imu::Error> {
        if !self.magnetic_supported {
            return Err(imu::Error::Unsupported);
        }
        if self.streaming || self.starting {
            return Err(imu::Error::Invalid("请先停止肌电采集再读取磁场"));
        }
        let reply = self.transact_inner(&[imu::GET_MAG], true)?;
        imu::MagneticSample::parse(&reply)
    }

    fn diagnostics(&mut self) -> Result<String, String> {
        if self.streaming {
            return Err("请先停止采集再查询板端诊断".into());
        }
        let status = self.transact(&[0x02])?;
        let diag = self.transact(&[frontend::GET_DIAG])?;
        let link = self.transact(&[0x0B])?;
        let text = format_diagnostics(&status, &diag, &link)?;
        Ok(format!(
            "Dongle USB 控制 {} · 接收间隔最大 {:.1} ms · 解帧丢弃 {} 字节\n{text}",
            self.usb_version, self.max_gap_ms, self.wire.rejected
        ))
    }

    fn open(port_name: &str, target: Option<BlePeer>, events: EventSink) -> Result<Self, String> {
        let mut port = serialport::new(port_name, 115200)
            .timeout(Duration::from_millis(10))
            .open()
            .map_err(|e| format!("无法打开 {port_name}：{e}"))?;
        port.write_data_terminal_ready(true)
            .map_err(|e| e.to_string())?;
        let mut link = Self {
            port: Box::new(SerialIo(port)),
            wire: WireDecoder::default(),
            decoder: MixedV10Decoder::default(),
            next_id: 0,
            epoch: None,
            events,
            streaming: false,
            starting: false,
            staged: Vec::new(),
            last_data: None,
            max_gap_ms: 0.0,
            reads: 0,
            closing: false,
            usb_version: "2.1.0".into(),
            battery_supported: false,
            imu_preview_supported: false,
            magnetic_supported: false,
        };
        let hello = link.hello_info()?;
        let target_supported = hello[2] >= TARGET_CONTROL_MIN_PATCH;
        if let Some(peer) = target {
            if !target_supported {
                return Err(format!(
                    "定向连接目标手环 {} 需要 Dongle USB 控制固件 2.1.{TARGET_CONTROL_MIN_PATCH} 或更新版本（当前 2.1.{}）",
                    peer.mac_string(),
                    hello[2]
                ));
            }
            link.transact(&peer.target_command())?;
        } else {
            link.transact(&[CONNECT])?;
        }
        let deadline = Instant::now() + Duration::from_secs(18);
        loop {
            if link.hello()? {
                break;
            }
            if Instant::now() >= deadline {
                return Err(match target {
                    Some(peer) => format!(
                        "Dongle 未连接到目标手环 {}，请确认该手环已开机且未被其他设备占用",
                        peer.mac_string()
                    ),
                    None => "Dongle 未连接到 EMG-8CH，请确认板子供电和距离".into(),
                });
            }
            thread::sleep(Duration::from_millis(150));
        }
        let info = link.hello_info()?;
        if info[3] != 1 {
            return Err("Dongle 会话或 USB 控制版本读回无效".into());
        }
        let usb_version = format!("{}.{}.{}", info[0], info[1], info[2]);
        link.imu_preview_supported = info[2] >= 3;
        link.magnetic_supported = info[2] >= 13;
        link.epoch = Some(u32::from_le_bytes(info[4..8].try_into().unwrap()));
        let connected_peer = if info[2] >= TARGET_CONTROL_MIN_PATCH {
            let actual = parse_peer_reply(&link.transact(&[GET_PEER])?)?;
            if let Some(expected) = target
                && actual != expected
            {
                let _ = link.transact(&[DISCONNECT]);
                return Err(format!(
                    "Dongle 连接到的手环 {} 与目标 {} 不一致，已断开以防串设备",
                    actual.mac_string(),
                    expected.mac_string()
                ));
            }
            Some(actual)
        } else {
            None
        };
        link.transact(&[STOP])?;
        let info = link.transact(&[frontend::GET_INFO])?;
        let (mut metadata, rate) = metadata_from_info(&info).ok_or("EMG 设备信息无效")?;
        link.battery_supported = battery::dongle_supported(&usb_version)
            && battery::firmware_supported(&metadata.firmware);
        link.usb_version = usb_version.clone();
        let frontend = link.frontend()?;
        metadata
            .protocol
            .push_str(&format!(" / Dongle USB {usb_version}"));
        if let Some(peer) = connected_peer {
            metadata
                .protocol
                .push_str(&format!(" / MAC {}", peer.mac_string()));
        }
        let connected_label = match connected_peer {
            Some(peer) => format!("{port_name} ({})", peer.mac_string()),
            None => port_name.into(),
        };
        link.event(Event::Connected(connected_label))?;
        link.event(Event::SampleRate(rate))?;
        link.event(Event::DeviceMetadata(metadata))?;
        link.event(Event::FrontendConfig(frontend))?;
        Ok(link)
    }
}

/// Scan advertising `EMG-8CH` boards through an idle Dongle (requires firmware 2.1.14+).
/// The receiver is returned to idle (`DISCONNECT`) before this function returns.
pub fn scan_boards(port_name: &str, duration: Duration) -> Result<Vec<ScannedBoard>, String> {
    let mut port = serialport::new(port_name, 115200)
        .timeout(Duration::from_millis(10))
        .open()
        .map_err(|e| format!("无法打开 {port_name}：{e}"))?;
    port.write_data_terminal_ready(true)
        .map_err(|e| e.to_string())?;
    let noop_sink = EventSink::new(|_| Ok(()));
    let mut link = Link {
        port: Box::new(SerialIo(port)),
        wire: WireDecoder::default(),
        decoder: MixedV10Decoder::default(),
        next_id: 0,
        epoch: None,
        events: noop_sink,
        streaming: false,
        starting: false,
        staged: Vec::new(),
        last_data: None,
        max_gap_ms: 0.0,
        reads: 0,
        closing: true,
        usb_version: "2.1.0".into(),
        battery_supported: false,
        imu_preview_supported: false,
        magnetic_supported: false,
    };
    let hello = link.hello_info()?;
    if hello[2] < TARGET_CONTROL_MIN_PATCH {
        return Err(format!(
            "Dongle 扫描功能需要 USB 控制固件 2.1.{TARGET_CONTROL_MIN_PATCH} 或更新版本（当前 2.1.{}）",
            hello[2]
        ));
    }
    link.transact(&[SCAN_START])?;
    let scan_window = duration.clamp(Duration::from_millis(300), Duration::from_secs(10));
    let deadline = Instant::now() + scan_window;
    let mut seen: std::collections::BTreeMap<(u8, [u8; 6]), i8> = std::collections::BTreeMap::new();
    let collect = (|| -> Result<(), String> {
        while Instant::now() < deadline {
            let mut offset = 0u8;
            loop {
                let reply = link.transact(&[SCAN_LIST, offset])?;
                let (total, page) = parse_scan_list_page(&reply)?;
                let count = page.len();
                for board in page {
                    seen.insert((board.peer.addr_type, board.peer.mac), board.rssi_dbm);
                }
                offset = offset.saturating_add(count as u8);
                if count == 0 || offset >= total {
                    break;
                }
            }
            thread::sleep(Duration::from_millis(120));
        }
        Ok(())
    })();
    let _ = link.transact(&[DISCONNECT]);
    collect?;
    let mut boards: Vec<ScannedBoard> = seen
        .into_iter()
        .map(|((addr_type, mac), rssi_dbm)| ScannedBoard {
            peer: BlePeer { addr_type, mac },
            rssi_dbm,
        })
        .collect();
    boards.sort_by_key(|a| std::cmp::Reverse(a.rssi_dbm));
    Ok(boards)
}

const EVENT_SOFT_CAPACITY: usize = 4096;
const EVENT_RESERVED_TERMINAL: usize = 2;

fn bounded_sink(
    tx: crossbeam_channel::Sender<Event>,
    closing: std::sync::Arc<std::sync::atomic::AtomicBool>,
) -> EventSink {
    EventSink::new(move |event| {
        if tx.len() >= EVENT_SOFT_CAPACITY {
            let terminal = matches!(event, Event::Disconnected)
                || (matches!(event, Event::Error(_))
                    && closing.load(std::sync::atomic::Ordering::Acquire));
            if !terminal {
                return Err(DeliveryError::Full);
            }
        }
        tx.try_send(event).map_err(|error| {
            if error.is_full() {
                DeliveryError::Full
            } else {
                DeliveryError::Closed
            }
        })
    })
}

pub fn spawn(port_name: String) -> Transport {
    spawn_target(port_name, None)
}

pub fn spawn_target(port_name: String, target: Option<BlePeer>) -> Transport {
    let (command, commands) = crossbeam_channel::bounded(64);
    let (tx, events) = crossbeam_channel::bounded(EVENT_SOFT_CAPACITY + EVENT_RESERVED_TERMINAL);
    let closing = std::sync::Arc::new(std::sync::atomic::AtomicBool::new(false));
    let sink = bounded_sink(tx, closing.clone());
    let _ = spawn_into_inner(port_name, target, commands, sink, Some(closing));
    Transport { command, events }
}

fn spawn_into_inner<C>(
    port_name: String,
    target: Option<BlePeer>,
    commands: Receiver<C>,
    events: EventSink,
    closing: Option<std::sync::Arc<std::sync::atomic::AtomicBool>>,
) -> thread::JoinHandle<()>
where
    C: TryInto<Command> + Send + 'static,
{
    thread::Builder::new()
        .name(format!("emg-dongle-{port_name}"))
        .spawn(move || {
            let link = match Link::open(&port_name, target, events.clone()) {
                Ok(link) => link,
                Err(error) => {
                    if let Some(flag) = &closing {
                        flag.store(true, std::sync::atomic::Ordering::Release);
                    }
                    let _ = events.send(Event::Error(error));
                    let _ = events.send(Event::Disconnected);
                    return;
                }
            };
            run_worker(link, commands, events, closing);
        })
        .expect("EMG Dongle worker")
}

#[derive(Debug, PartialEq)]
enum Step {
    Continue,
    Exit,
}

fn handle_command<C: TryInto<Command>>(link: &mut Link, raw_command: C) -> Result<Step, String> {
    let Ok(command) = raw_command.try_into() else {
        link.event(Event::Error("Dongle 不支持此操作".into()))?;
        return Ok(Step::Continue);
    };
    match command {
        Command::Write(bytes) => {
            if let Some(request) = mapped_request(&bytes) {
                if battery::is_command(&request) {
                    let result = if link.battery_supported {
                        link.transact_inner(&request, true)
                            .map_err(|error| match error {
                                imu::Error::Unsupported => battery::Error::Unsupported,
                                other => battery::Error::Transport(other.to_string()),
                            })
                            .and_then(|reply| battery::parse(&reply))
                    } else {
                        Err(battery::Error::Unsupported)
                    };
                    link.event(Event::EmgBatteryStatus(result))?;
                    return Ok(Step::Continue);
                }
                if request == [imu::GET_MAG] {
                    let result = link.read_magnetic();
                    link.event(Event::EmgMagneticSample {
                        result,
                        received_at: Instant::now(),
                    })?;
                    return Ok(Step::Continue);
                }
                if imu::is_command(&request) {
                    let result = link
                        .transact_inner(&request, true)
                        .and_then(|reply| imu::parse(&reply, request[0]));
                    let measuring = request[0] == imu::GET_IMU
                        && result
                            .as_ref()
                            .is_ok_and(|status| status.state == imu::State::On);
                    link.event(Event::EmgImuStatus {
                        command: request[0],
                        result,
                    })?;
                    if measuring {
                        let stream = link.subscribe_imu();
                        link.event(Event::EmgImuStreamStatus(stream))?;
                    }
                    return Ok(Step::Continue);
                }
                match request.first().copied() {
                    Some(START) => link.start()?,
                    Some(STOP) => link.stop()?,
                    _ => {
                        link.transact(&request)?;
                        if request.first() == Some(&frontend::SET_RLD) {
                            let config = link.frontend()?;
                            link.event(Event::FrontendConfig(config))?;
                        }
                    }
                }
            }
            Ok(Step::Continue)
        }
        Command::StopAndDrain => {
            let was_streaming = link.streaming;
            let result = link.stop();
            link.event(Event::Stopped(result.clone()))?;
            if !was_streaming || link.streaming {
                result?;
            }
            Ok(Step::Continue)
        }
        Command::QueryDiagnostics => {
            let result = link.diagnostics();
            link.event(Event::DeviceDiagnostics(result))?;
            Ok(Step::Continue)
        }
        Command::Shutdown | Command::Disconnect => Ok(Step::Exit),
        _ => {
            link.event(Event::Error("Dongle 不支持此操作".into()))?;
            Ok(Step::Continue)
        }
    }
}

fn run_worker<C>(
    mut link: Link,
    commands: Receiver<C>,
    events: EventSink,
    closing: Option<std::sync::Arc<std::sync::atomic::AtomicBool>>,
) where
    C: TryInto<Command>,
{
    let mut heartbeat = Instant::now();
    let result: Result<(), String> = (|| {
        loop {
            loop {
                let raw_command = match commands.try_recv() {
                    Ok(command) => command,
                    Err(crossbeam_channel::TryRecvError::Empty) => break,
                    Err(crossbeam_channel::TryRecvError::Disconnected) => return Ok(()),
                };
                match handle_command(&mut link, raw_command)? {
                    Step::Continue => {}
                    Step::Exit => return Ok(()),
                }
            }
            link.read()?;
            if heartbeat.elapsed() >= Duration::from_secs(1) {
                if !link.hello()? {
                    return Err("Dongle BLE 链路已断开".into());
                }
                link.event(Event::SerialMetrics {
                    max_read_gap_ms: link.max_gap_ms,
                    reads: link.reads,
                })?;
                heartbeat = Instant::now();
            }
        }
    })();
    if let Some(flag) = &closing {
        flag.store(true, std::sync::atomic::Ordering::Release);
    }
    if let Err(error) = result {
        let _ = events.send(Event::Error(error));
    }
    link.closing = true;
    if link.streaming {
        let _ = link.stop();
    }
    let _ = link.transact(&[DISCONNECT]);
    let _ = events.send(Event::Disconnected);
}

#[cfg(test)]
mod tests {
    use super::*;

    fn response(id: u16, status: u8, payload: &[u8]) -> Vec<u8> {
        let mut bytes = request(id, &[&[status], payload].concat());
        bytes[1] = 0xD1;
        bytes
    }

    fn sample(sequence: u8) -> Vec<u8> {
        let mut bytes = vec![0xA5, 0x5E, sequence, 1, 0, 0];
        bytes.extend_from_slice(&[0xA5, 0xD1, 1]);
        bytes.resize(30, 0);
        bytes
    }

    #[test]
    fn crc_and_request_match_golden_vectors() {
        assert_eq!(crc16(b"123456789"), 0x29B1);
        assert_eq!(
            request(0x1234, &[5]),
            vec![0xA5, 0xD0, 1, 0x34, 0x12, 1, 5, 0xD2, 0x13]
        );
    }

    #[test]
    fn fragmented_imu_and_emg_frames_preserve_boundaries() {
        const IMU_GOLDEN: [u8; 24] = [
            0xA5, 0xD2, 1, 0, 0, 16, b'R', 7, 0xA5, 0x5E, 0, 0xA5, 0xD1, 1, 0x80, 0, 0xFF, 0xFF,
            0x10, 0, 0, 0x40, 0x04, 0x42,
        ];
        let parsed = imu::RawSample::parse(&IMU_GOLDEN[6..22]).unwrap();
        let bytes = [
            sample(255),
            IMU_GOLDEN.to_vec(),
            response(5, 0, &[]),
            sample(0),
        ]
        .concat();
        let mut wire = WireDecoder::default();
        wire.feed(&bytes);
        assert_eq!(wire.next(), Some(Packet::Data(sample(255))));
        assert_eq!(wire.next(), Some(Packet::Imu(parsed)));
        assert_eq!(
            wire.next(),
            Some(Packet::Reply {
                id: 5,
                status: 0,
                payload: vec![]
            })
        );
        assert_eq!(wire.next(), Some(Packet::Data(sample(0))));
        assert_eq!(wire.rejected, 0);
    }

    #[test]
    fn ble_peer_and_scan_list_parsing() {
        let peer = BlePeer::parse_mac("AA:BB:CC:DD:EE:FF", 1).unwrap();
        assert_eq!(peer.addr_type, 1);
        assert_eq!(peer.mac, [0xFF, 0xEE, 0xDD, 0xCC, 0xBB, 0xAA]);
        assert_eq!(peer.mac_string(), "AA:BB:CC:DD:EE:FF");
        assert_eq!(peer.short_id(), "EEFF");
        assert!(BlePeer::parse_mac("AA:BB:CC", 0).is_none());

        let page = vec![
            2,
            1,
            0x11,
            0x22,
            0x33,
            0x44,
            0x55,
            0x66,
            (-58_i8) as u8,
            0,
            0xAA,
            0xBB,
            0xCC,
            0xDD,
            0xEE,
            0xFF,
            (-72_i8) as u8,
        ];
        let (total, boards) = parse_scan_list_page(&page).unwrap();
        assert_eq!(total, 2);
        assert_eq!(boards.len(), 2);
        assert_eq!(boards[0].peer.mac_string(), "66:55:44:33:22:11");
        assert_eq!(boards[1].peer.mac_string(), "FF:EE:DD:CC:BB:AA");
    }
}

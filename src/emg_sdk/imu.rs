//! Integrated CH585F V3 IMU measurement control and six-axis preview protocol.
use std::{
    collections::VecDeque,
    fmt,
    sync::Arc,
    time::{Duration, Instant},
};

pub const SET_IMU: u8 = 0x13;
pub const GET_IMU: u8 = 0x14;
/// Read one MMC5603 sample while IMU measurement is enabled and EMG is stopped.
pub const GET_MAG: u8 = 0x19;

#[derive(Clone, Copy, Debug, PartialEq, serde::Serialize)]
pub struct MagneticSample {
    /// Native sensor X/Y/Z in microteslas, before board-specific calibration.
    pub ut: [f32; 3],
}

impl MagneticSample {
    pub fn parse(reply: &[u8]) -> Result<Self, Error> {
        if reply.len() != 20 || reply[1] != GET_MAG {
            return Err(Error::Invalid("磁场响应"));
        }
        if reply[0] != 0 {
            return Err(Error::Rejected(reply[0]));
        }
        if reply[2] != 3 || reply[3] & 0x40 == 0 {
            return Err(Error::Invalid("磁场尚未就绪"));
        }
        let mut ut = [0.; 3];
        for (axis, bytes) in ut.iter_mut().zip(reply[4..16].as_chunks::<4>().0) {
            let count = u32::from_le_bytes(*bytes);
            if count > 0xfffff {
                return Err(Error::Invalid("磁场计数越界"));
            }
            *axis = (count as i32 - 524288) as f32 * (100. / 16384.);
        }
        Ok(Self { ut })
    }
}

pub const PREVIEW_HISTORY_SECONDS: f64 = 5.0;
/// Sized for at least 5 seconds at up to 200 Hz without truncating the trend window.
pub const PREVIEW_CAPACITY: usize = 1024;
pub const PREVIEW_STALE_AFTER: Duration = Duration::from_millis(500);

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct RawSample {
    pub sequence: u8,
    pub tick: u16,
    gyro: [i16; 3],
    accel: [i16; 3],
}

impl RawSample {
    pub fn parse(bytes: &[u8]) -> Option<Self> {
        let packet: &[u8; 16] = bytes.try_into().ok()?;
        let &[b'R', sequence, tick_low, tick_high, raw @ ..] = packet else {
            return None;
        };
        let axis = |offset: usize| i16::from_le_bytes([raw[offset], raw[offset + 1]]);
        Some(Self {
            sequence,
            tick: u16::from_le_bytes([tick_low, tick_high]),
            gyro: [axis(0), axis(2), axis(4)],
            accel: [axis(6), axis(8), axis(10)],
        })
    }

    pub fn gyro_raw(self) -> [i16; 3] {
        self.gyro
    }

    pub fn accel_raw(self) -> [i16; 3] {
        self.accel
    }

    pub fn gyro_dps(self) -> [f32; 3] {
        self.gyro.map(|axis| f32::from(axis) * 0.035)
    }

    pub fn accel_g(self) -> [f32; 3] {
        self.accel.map(|axis| f32::from(axis) * 0.000_244)
    }
}

#[derive(Clone, Copy, Debug, PartialEq, Eq, serde::Serialize)]
#[serde(rename_all = "snake_case")]
pub enum State {
    Off,
    Starting,
    On,
    Stopping,
    Fault,
}

impl State {
    pub fn label(self) -> &'static str {
        match self {
            Self::Off => "已关闭",
            Self::Starting => "正在开启",
            Self::On => "测量已开启",
            Self::Stopping => "正在关闭",
            Self::Fault => "设备故障",
        }
    }
}

#[derive(Clone, Debug, PartialEq, Eq, serde::Serialize)]
pub struct Status {
    pub requested: bool,
    pub state: State,
    pub error: u8,
    pub configured: u8,
    pub error_count: u32,
    pub generation: u32,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    Unsupported,
    Rejected(u8),
    Invalid(&'static str),
    Transport(String),
}

impl fmt::Display for Error {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Unsupported => f.write_str("当前固件或 Dongle 不支持 IMU 测量开关"),
            Self::Rejected(code) => write!(f, "设备拒绝 IMU 命令（0x{code:02X}）"),
            Self::Invalid(reason) => write!(f, "IMU 响应无效：{reason}"),
            Self::Transport(reason) => f.write_str(reason),
        }
    }
}

impl std::error::Error for Error {}

impl Status {
    pub fn six_axis_only(&self) -> bool {
        self.configured == 1
    }
}

pub fn is_command(request: &[u8]) -> bool {
    matches!(request, [GET_IMU] | [SET_IMU, 0..=1])
}

pub fn parse(reply: &[u8], command: u8) -> Result<Status, Error> {
    if !matches!(command, SET_IMU | GET_IMU) || reply.len() != 20 {
        return Err(Error::Invalid("长度/命令"));
    }
    if reply[1] != command {
        return Err(Error::Invalid("命令回显"));
    }
    match reply[0] {
        0 => {}
        1 | 5 => return Err(Error::Unsupported),
        code => return Err(Error::Rejected(code)),
    }
    if reply[2] != 1 || reply[3] != 1 {
        return Err(Error::Invalid("版本/能力"));
    }
    if reply[4] > 1 || reply[7] & !3 != 0 || reply[16..].iter().any(|v| *v != 0) {
        return Err(Error::Invalid("字段/保留位"));
    }
    let state = match reply[5] {
        0 => State::Off,
        1 => State::Starting,
        2 => State::On,
        3 => State::Stopping,
        4 => State::Fault,
        _ => return Err(Error::Invalid("状态值")),
    };
    if matches!(state, State::On | State::Off)
        && !matches!((reply[7], reply[6]), (3, 0) | (1, 4 | 5))
    {
        return Err(Error::Invalid("稳定状态与传感器配置不一致"));
    }
    if (state == State::On && reply[4] != 1) || (state == State::Off && reply[4] != 0) {
        return Err(Error::Invalid("稳定状态与请求不一致"));
    }
    if matches!(state, State::Starting | State::Stopping | State::Fault) && reply[7] != 0 {
        return Err(Error::Invalid("过渡/故障状态配置标志无效"));
    }
    if reply[6] > 6 {
        return Err(Error::Invalid("错误码"));
    }
    Ok(Status {
        requested: reply[4] != 0,
        state,
        error: reply[6],
        configured: reply[7],
        error_count: u32::from_le_bytes(reply[8..12].try_into().unwrap()),
        generation: u32::from_le_bytes(reply[12..16].try_into().unwrap()),
    })
}

#[derive(Clone, Debug, Default)]
pub struct View {
    pub supported: Option<bool>,
    pub status: Option<Status>,
    pub busy: bool,
    pub error: Option<String>,
    pub stream: Option<Result<(), String>>,
    samples: Arc<VecDeque<(RawSample, Instant)>>,
}

impl View {
    pub fn is_measuring(&self) -> bool {
        !self.busy
            && self.error.is_none()
            && self
                .status
                .as_ref()
                .is_some_and(|status| status.state == State::On)
    }

    pub fn fresh_sample(&self, now: Instant) -> Option<RawSample> {
        let &(sample, received) = self.samples.back()?;
        (self.is_measuring() && now.saturating_duration_since(received) < PREVIEW_STALE_AFTER)
            .then_some(sample)
    }

    pub fn preview_history(&self, now: Instant) -> impl Iterator<Item = (RawSample, Instant)> + '_ {
        let measuring = self.is_measuring();
        self.samples.iter().copied().filter(move |&(_, received)| {
            measuring
                && now.saturating_duration_since(received).as_secs_f64() <= PREVIEW_HISTORY_SECONDS
        })
    }

    pub fn can_set(&self) -> bool {
        self.supported == Some(true) && self.status.is_some() && !self.busy
    }

    pub fn label(&self) -> &str {
        if let Some(error) = &self.error {
            return error;
        }
        if self.supported == Some(false) {
            return "当前固件或 Dongle 不支持";
        }
        if self.busy {
            return "正在读取并确认设备实际状态…";
        }
        self.status
            .as_ref()
            .map(|s| s.state.label())
            .unwrap_or("状态未确认")
    }
}

#[derive(Default)]
pub struct Controller {
    pub view: View,
    expected: Option<u8>,
    target: Option<bool>,
    generation: Option<u32>,
    deadline: Option<Instant>,
    next_query: Option<Instant>,
}

impl Controller {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    pub fn receive_sample(&mut self, sample: RawSample, received: Instant) {
        if !self.view.is_measuring() {
            return;
        }
        let samples = Arc::make_mut(&mut self.view.samples);
        if samples.back().is_some_and(|&(_, last)| {
            received.saturating_duration_since(last) >= PREVIEW_STALE_AFTER
        }) {
            samples.clear();
        }
        while samples.front().is_some_and(|&(_, at)| {
            received.saturating_duration_since(at).as_secs_f64() > PREVIEW_HISTORY_SECONDS
        }) || samples.len() >= PREVIEW_CAPACITY
        {
            samples.pop_front();
        }
        samples.push_back((sample, received));
    }

    pub fn probe(&mut self, now: Instant) -> Vec<u8> {
        self.reset();
        self.begin(GET_IMU, now);
        vec![GET_IMU]
    }

    fn begin(&mut self, command: u8, now: Instant) {
        self.view.busy = true;
        self.view.error = None;
        self.view.samples = Arc::default();
        self.expected = Some(command);
        self.deadline = Some(now + Duration::from_secs(8));
        self.next_query = None;
    }

    pub fn set(&mut self, enabled: bool, now: Instant) -> Result<Vec<u8>, String> {
        if !self.view.can_set() {
            return Err("请先读取并确认 IMU 状态".into());
        }
        self.target = Some(enabled);
        self.generation = self.view.status.as_ref().map(|status| status.generation);
        self.begin(SET_IMU, now);
        Ok(vec![SET_IMU, u8::from(enabled)])
    }

    fn fail(&mut self, message: String) {
        self.view.busy = false;
        self.view.error = Some(message);
        self.expected = None;
        self.deadline = None;
        self.next_query = None;
        self.target = None;
    }

    pub fn receive(&mut self, command: u8, result: Result<Status, Error>, now: Instant) {
        if self.expected != Some(command) {
            return;
        }
        if self.deadline.is_some_and(|deadline| now >= deadline) {
            self.tick(now);
            return;
        }
        self.expected = None;
        let status = match result {
            Ok(status) => status,
            Err(error) => {
                self.view.status = None;
                if error == Error::Unsupported {
                    self.view.supported = Some(false);
                }
                self.fail(error.to_string());
                return;
            }
        };
        self.view.supported = Some(true);
        if let Some(target) = self.target {
            if status.requested != target {
                self.view.status = None;
                self.fail("IMU 请求状态读回不匹配".into());
                return;
            }
            if command == SET_IMU {
                if self.generation == Some(status.generation) {
                    self.view.status = None;
                    self.fail("IMU SET 返回旧操作版本，状态未确认".into());
                    return;
                }
                self.generation = Some(status.generation);
            } else if self.generation != Some(status.generation) {
                self.view.status = None;
                self.fail("IMU 操作版本发生变化，状态未确认".into());
                return;
            }
        }
        let terminal = matches!(status.state, State::Off | State::On);
        let fault = status.state == State::Fault;
        let matches_target = self
            .target
            .is_none_or(|target| target == (status.state == State::On));
        let error_code = status.error;
        if status.state != State::On {
            self.view.samples = Arc::default();
            self.view.stream = None;
        }
        self.view.status = Some(status);
        if fault {
            self.fail(format!(
                "IMU 设备故障（错误 {error_code}），请关闭或重新读取"
            ));
        } else if command == GET_IMU && terminal && matches_target {
            self.view.busy = false;
            self.deadline = None;
            self.target = None;
        } else {
            self.next_query = Some(now + Duration::from_millis(150));
        }
    }

    pub fn tick(&mut self, now: Instant) -> Option<Vec<u8>> {
        if self.deadline.is_some_and(|deadline| now >= deadline) {
            self.view.status = None;
            self.fail("IMU 状态确认超时；实际状态未知，请重新读取或断开设备".into());
            return None;
        }
        if self.expected.is_none() && self.next_query.is_some_and(|next| now >= next) {
            self.next_query = None;
            self.expected = Some(GET_IMU);
            return Some(vec![GET_IMU]);
        }
        None
    }

    pub fn send_failed(&mut self, reason: String) {
        self.view.status = None;
        self.fail(reason);
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn reply(
        command: u8,
        requested: bool,
        state: u8,
        mask: u8,
        error: u8,
        generation: u8,
    ) -> [u8; 20] {
        [
            0,
            command,
            1,
            1,
            u8::from(requested),
            state,
            error,
            mask,
            0,
            0,
            0,
            0,
            generation,
            0,
            0,
            0,
            0,
            0,
            0,
            0,
        ]
    }

    #[test]
    fn accepts_only_documented_stable_sensor_configurations() {
        for (state, requested) in [(0, false), (2, true)] {
            for (mask, error) in [(3, 0), (1, 4), (1, 5)] {
                let status =
                    parse(&reply(GET_IMU, requested, state, mask, error, 1), GET_IMU).unwrap();
                assert_eq!(status.six_axis_only(), mask == 1);
            }
            for (mask, error) in [(1, 0), (1, 2), (2, 0), (3, 4), (0, 0)] {
                assert!(parse(&reply(GET_IMU, requested, state, mask, error, 1), GET_IMU).is_err());
            }
        }
        assert!(parse(&reply(GET_IMU, false, 2, 1, 4, 1), GET_IMU).is_err());
        assert!(parse(&reply(GET_IMU, true, 1, 1, 4, 1), GET_IMU).is_err());
    }

    #[test]
    fn decodes_signed_six_axis_samples_and_retains_full_five_second_window_at_100hz() {
        let bytes = [
            b'R', 255, 0xfe, 0xff, 100, 0, 156, 255, 0, 128, 0, 0, 0, 16, 0, 240,
        ];
        let sample = RawSample::parse(&bytes).unwrap();
        assert_eq!((sample.sequence, sample.tick), (255, 65534));
        assert_eq!(sample.gyro, [100, -100, i16::MIN]);
        assert_eq!(sample.accel, [0, 4096, -4096]);
        assert!((sample.gyro_dps()[1] + 3.5).abs() < 0.001);
        assert!((sample.accel_g()[1] - 0.999_424).abs() < 0.001);

        let now = Instant::now();
        let mut controller = Controller::default();
        controller.probe(now);
        controller.receive(
            GET_IMU,
            parse(&reply(GET_IMU, true, 2, 3, 0, 1), GET_IMU),
            now,
        );
        for step in 0..500_u64 {
            controller.receive_sample(sample, now + Duration::from_millis(step * 10));
        }
        let end = now + Duration::from_millis(4990);
        assert_eq!(controller.view.preview_history(end).count(), 500);
    }
}

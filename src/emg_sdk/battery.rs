//! Read-only CH585F battery telemetry (MCU ADC, independent of ADS1298 channels).
use std::time::{Duration, Instant};

pub const GET_BATTERY: u8 = 0x15;
pub const POLL_INTERVAL: Duration = Duration::from_secs(10);
pub const STALE_AFTER: Duration = Duration::from_secs(25);
const RESPONSE_TIMEOUT: Duration = Duration::from_secs(8);

#[derive(Clone, Debug, PartialEq, Eq, serde::Serialize)]
pub struct Status {
    pub supported: bool,
    pub valid: bool,
    pub fault: bool,
    pub saturated: bool,
    pub millivolts: u16,
    pub raw_adc: u16,
    pub sample_counter: u32,
    pub age_ms: u32,
    pub adc_pin_mv: u16,
}

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Error {
    Unsupported,
    Invalid(&'static str),
    Rejected(u8),
    Transport(String),
}

impl std::fmt::Display for Error {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Unsupported => f.write_str("固件或 Dongle 不支持电池电压读取"),
            Self::Invalid(reason) => write!(f, "电池响应无效：{reason}"),
            Self::Rejected(code) => write!(f, "电池读取被拒绝（0x{code:02X}）"),
            Self::Transport(reason) => f.write_str(reason),
        }
    }
}

impl std::error::Error for Error {}

pub fn is_command(request: &[u8]) -> bool {
    request == [GET_BATTERY]
}

pub fn parse(reply: &[u8]) -> Result<Status, Error> {
    if reply.len() != 20 || reply[1] != GET_BATTERY {
        return Err(Error::Invalid("长度/命令回显"));
    }
    match reply[0] {
        0 => {}
        1 | 5 => return Err(Error::Unsupported),
        code => return Err(Error::Rejected(code)),
    }
    let data = &reply[2..];
    if data[0] != 1 || data[1] & !0x0F != 0 || data[16..] != [0, 0] {
        return Err(Error::Invalid("版本/标志/保留位"));
    }
    let flags = data[1];
    if flags & 2 != 0 && (flags & 1 == 0 || flags & 0x0C != 0) {
        return Err(Error::Invalid("有效标志与能力/故障不一致"));
    }
    Ok(Status {
        supported: flags & 1 != 0,
        valid: flags & 2 != 0,
        fault: flags & 4 != 0,
        saturated: flags & 8 != 0,
        millivolts: u16::from_le_bytes(data[2..4].try_into().unwrap()),
        raw_adc: u16::from_le_bytes(data[4..6].try_into().unwrap()),
        sample_counter: u32::from_le_bytes(data[6..10].try_into().unwrap()),
        age_ms: u32::from_le_bytes(data[10..14].try_into().unwrap()),
        adc_pin_mv: u16::from_le_bytes(data[14..16].try_into().unwrap()),
    })
}

fn version(text: &str) -> Option<(u16, u16, u16)> {
    let mut parts = text.split('.');
    let value = (
        parts.next()?.parse().ok()?,
        parts.next()?.parse().ok()?,
        parts.next()?.parse().ok()?,
    );
    parts.next().is_none().then_some(value)
}

pub fn firmware_supported(text: &str) -> bool {
    version(text).is_some_and(|v| v.0 == 1 && v >= (1, 11, 2))
}

pub fn dongle_supported(text: &str) -> bool {
    version(text).is_some_and(|v| v.0 == 2 && v >= (2, 1, 2))
}

pub fn capability(firmware: &str, protocol: &str, dongle: bool) -> Result<(), &'static str> {
    if !firmware_supported(firmware) {
        return Err("板端版本未知或早于 1.11.2，未查询电池");
    }
    if dongle {
        // Targeted connections add a separate MAC field after the USB version.
        // Only parse the exact version field. Missing or duplicate fields are ambiguous.
        let mut versions = protocol
            .split(" / ")
            .filter_map(|field| field.strip_prefix("Dongle USB "));
        if !versions.next().is_some_and(dongle_supported) || versions.next().is_some() {
            return Err("Dongle 版本未知或早于 2.1.2，未查询电池");
        }
    }
    Ok(())
}

/// Board-reported sample age mapped onto host time. The firmware's
/// "no sample yet" sentinel (`0xFFFF_FFFF`) never becomes a sample time, and
/// an age that predates the host `Instant` epoch (fresh boot with an
/// already-running board) stays unrepresentable instead of fabricating a
/// timestamp.
fn sample_time(age_ms: u32, now: Instant) -> Option<Instant> {
    if age_ms == u32::MAX {
        return None;
    }
    now.checked_sub(Duration::from_millis(u64::from(age_ms)))
}

#[derive(Clone, Debug)]
pub struct View {
    pub status: Option<Status>,
    pub error: Option<String>,
    pub sampled_at: Option<Instant>,
    pub busy: bool,
}

impl Default for View {
    fn default() -> Self {
        Self {
            status: None,
            error: Some("设备版本或电池状态未知".into()),
            sampled_at: None,
            busy: false,
        }
    }
}

impl View {
    pub fn is_stale(&self, now: Instant) -> bool {
        self.sampled_at
            .is_some_and(|at| now.saturating_duration_since(at) >= STALE_AFTER)
    }

    pub fn label(&self, now: Instant) -> String {
        if self.error.is_some() {
            return "电池 不可用".into();
        }
        if self.is_stale(now) {
            return "电池 已过期".into();
        }
        match &self.status {
            Some(status) if status.valid && self.sampled_at.is_some() => {
                format!("电池 {:.2} V", f64::from(status.millivolts) / 1000.0)
            }
            _ if self.busy || self.status.is_none() => "电池 读取中…".into(),
            _ => "电池 不可用".into(),
        }
    }

    pub fn detail(&self, now: Instant) -> String {
        let mut detail = "CH585F 独立 ADC 电池电压，每 10 秒查询；不是剩余电量百分比。".to_string();
        if let Some(error) = &self.error {
            detail.push_str(&format!("\n{error}"));
        }
        if let Some(status) = &self.status {
            detail.push_str(&format!(
                "\n最近响应：{} mV；原始 ADC {}；ADC 引脚 {} mV；采样序号 {}；板端样本年龄 {} ms",
                status.millivolts,
                status.raw_adc,
                status.adc_pin_mv,
                status.sample_counter,
                status.age_ms
            ));
        }
        if let Some(at) = self.sampled_at {
            detail.push_str(&format!(
                "\n样本距今 {:.1} 秒{}",
                now.saturating_duration_since(at).as_secs_f64(),
                if self.is_stale(now) {
                    "（已过期，不能作为当前电压）"
                } else {
                    ""
                }
            ));
        }
        detail
    }
}

#[derive(Default)]
pub struct Controller {
    pub view: View,
    enabled: bool,
    deadline: Option<Instant>,
    next_query: Option<Instant>,
}

impl Controller {
    pub fn reset(&mut self) {
        *self = Self::default();
    }

    pub fn configure(&mut self, capability: Result<(), &'static str>, now: Instant) {
        self.reset();
        match capability {
            Ok(()) => {
                self.enabled = true;
                self.view.error = None;
                self.next_query = Some(now);
            }
            Err(reason) => self.view.error = Some(reason.into()),
        }
    }

    pub fn tick(&mut self, now: Instant, can_query: bool) -> Option<Vec<u8>> {
        if self.deadline.is_some_and(|deadline| now >= deadline) {
            self.fail(Error::Transport("电池读取超时".into()));
        }
        if !self.enabled
            || !can_query
            || self.deadline.is_some()
            || self.next_query.is_none_or(|due| now < due)
        {
            return None;
        }
        self.view.busy = true;
        self.deadline = Some(now + RESPONSE_TIMEOUT);
        self.next_query = Some(now + POLL_INTERVAL);
        Some(vec![GET_BATTERY])
    }

    pub fn fail(&mut self, error: Error) {
        if error == Error::Unsupported {
            self.enabled = false;
        }
        self.view.error = Some(error.to_string());
        self.view.busy = false;
        self.deadline = None;
    }

    pub fn receive(&mut self, result: Result<Status, Error>, now: Instant) {
        let Some(deadline) = self.deadline else {
            return;
        };
        if now >= deadline {
            self.fail(Error::Transport("电池响应已超时".into()));
            return;
        }
        let status = match result {
            Ok(status) => status,
            Err(error) => {
                self.fail(error);
                return;
            }
        };
        if !status.supported {
            self.fail(Error::Unsupported);
            return;
        }
        let mut sampled_at = sample_time(status.age_ms, now);
        // Re-reading the same cached sample must never make it younger.
        if self
            .view
            .status
            .as_ref()
            .is_some_and(|old| old.sample_counter == status.sample_counter)
            && let (Some(old), Some(new)) = (self.view.sampled_at, sampled_at)
        {
            sampled_at = Some(old.min(new));
        }
        self.view.error = if status.saturated {
            Some("电池 ADC 已饱和".into())
        } else if status.fault {
            Some("电池 ADC 采样故障".into())
        } else if !status.valid || status.millivolts == 0 || sampled_at.is_none() {
            Some("没有有效电池电压样本".into())
        } else {
            None
        };
        self.view.sampled_at = sampled_at;
        self.view.status = Some(status);
        self.view.busy = false;
        self.deadline = None;
    }
}

#[cfg(test)]
mod tests;

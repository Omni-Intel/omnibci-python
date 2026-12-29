//! CH585F ADS1298 frontend configuration, shared by BLE and USB Dongle clients.
use omnibci_sdk::{ADS_CHANNELS, protocol::FrontendConfig};
use std::num::NonZeroU8;

pub const GET_INFO: u8 = 0x01;
pub(crate) const GET_DIAG: u8 = 0x09;
const SET_INPUT: u8 = 0x0A;
const SET_CHANNEL_MASK: u8 = 0x0C;
pub(crate) const GET_CHANNEL_MASK: u8 = 0x0D;
pub(crate) const SET_RLD: u8 = 0x0E;
pub(crate) const GET_RLD: u8 = 0x0F;
/// ADS1298 gain used by the CH585 firmware and sample decoder.
pub const FIXED_GAIN: u8 = 6;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum VerificationError {
    Unverified,
    InvalidConfiguration,
    ReadbackMismatch,
}

impl std::fmt::Display for VerificationError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::Unverified => "unverified EMG frontend configuration",
            Self::InvalidConfiguration => "invalid EMG ADS1298 frontend configuration",
            Self::ReadbackMismatch => "EMG frontend configuration readback mismatch",
        })
    }
}

impl std::error::Error for VerificationError {}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum SettingsError {
    InvalidMode,
    EmptyMask,
}

impl std::fmt::Display for SettingsError {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::InvalidMode => "invalid ADS1298 input mode",
            Self::EmptyMask => "at least one EMG channel must be enabled",
        })
    }
}

impl std::error::Error for SettingsError {}

/// Discriminants are the normalized modes in `FrontendConfig`.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
#[repr(u8)]
pub enum InputMode {
    Normal = 0,
    Shorted = 1,
    Test = 2,
}

impl TryFrom<u8> for InputMode {
    type Error = SettingsError;

    fn try_from(mode: u8) -> Result<Self, Self::Error> {
        match mode {
            0 => Ok(Self::Normal),
            1 => Ok(Self::Shorted),
            2 => Ok(Self::Test),
            _ => Err(SettingsError::InvalidMode),
        }
    }
}

impl InputMode {
    fn mux(self) -> u8 {
        match self {
            Self::Normal => 0x00,
            Self::Shorted => 0x01,
            Self::Test => 0x05,
        }
    }
}

/// Writable frontend settings. The EMG stream decoder uses a fixed gain of six.
#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Settings {
    pub mode: InputMode,
    enabled_mask: NonZeroU8,
    pub rld_enabled: bool,
}

impl Settings {
    /// Bit zero enables channel one.
    pub fn new(
        mode: InputMode,
        enabled_mask: u8,
        rld_enabled: bool,
    ) -> Result<Self, SettingsError> {
        Ok(Self {
            mode,
            enabled_mask: NonZeroU8::new(enabled_mask).ok_or(SettingsError::EmptyMask)?,
            rld_enabled,
        })
    }

    /// Construct from the normalized input mode and channels in display order.
    pub fn from_channels(
        mode: u8,
        enabled: &[bool; ADS_CHANNELS],
        rld_enabled: bool,
    ) -> Result<Self, SettingsError> {
        let mask = enabled
            .iter()
            .enumerate()
            .fold(0, |mask, (channel, &on)| mask | (u8::from(on) << channel));
        Self::new(InputMode::try_from(mode)?, mask, rld_enabled)
    }

    pub fn enabled_mask(&self) -> u8 {
        self.enabled_mask.get()
    }

    /// Send in order while stopped. Both transports read the settings back after SET_RLD.
    pub fn commands(&self) -> [[u8; 2]; 3] {
        [
            [SET_INPUT, self.mode.mux()],
            [SET_CHANNEL_MASK, self.enabled_mask()],
            [SET_RLD, u8::from(self.rld_enabled)],
        ]
    }

    fn report(&self) -> FrontendConfig {
        FrontendConfig {
            reference: self.rld_enabled.into(),
            mode: self.mode as u8,
            enabled_mask: self.enabled_mask(),
            bias_mask: 0,
            srb2_mask: 0,
            gains: [FIXED_GAIN; ADS_CHANNELS],
            verified: true,
        }
    }
}

/// Check the ADS1298 report shape, and optionally confirm a pending settings request.
pub fn verify_report(
    report: &FrontendConfig,
    expected: Option<&Settings>,
) -> Result<(), VerificationError> {
    if !report.verified {
        return Err(VerificationError::Unverified);
    }
    if report.bias_mask != 0
        || report.srb2_mask != 0
        || report.gains != [FIXED_GAIN; ADS_CHANNELS]
        || report.reference > 1
        || report.enabled_mask == 0
        || InputMode::try_from(report.mode).is_err()
    {
        return Err(VerificationError::InvalidConfiguration);
    }
    if expected.is_some_and(|settings| settings.report() != *report) {
        return Err(VerificationError::ReadbackMismatch);
    }
    Ok(())
}

fn payload(reply: &[u8], command: u8) -> Result<&[u8], String> {
    if reply.len() != 20 || reply[..2] != [0, command] {
        return Err(format!(
            "EMG 命令 0x{command:02X} 读回长度、状态或命令回显无效"
        ));
    }
    Ok(&reply[2..])
}

/// Decode the board's four 20-byte replies to GET_INFO, GET_DIAG, GET_CHANNEL_MASK and GET_RLD.
pub fn decode_readback(
    info: &[u8],
    diag: &[u8],
    mask: &[u8],
    rld: &[u8],
) -> Result<FrontendConfig, String> {
    let info = payload(info, GET_INFO)?;
    if usize::from(info[4]) != ADS_CHANNELS {
        return Err(format!("板端 ADS1298 通道数无效：{}", info[4]));
    }
    if info[6] != 0x00 {
        return Err(format!("暂不支持板端 ADS1298 增益码 0x{:02X}", info[6]));
    }
    let mux = payload(diag, GET_DIAG)?[0];
    let mode = [InputMode::Normal, InputMode::Shorted, InputMode::Test]
        .into_iter()
        .find(|mode| mode.mux() == mux)
        .ok_or_else(|| format!("板端返回未知输入模式 0x{mux:02X}"))?;
    let enabled_mask = payload(mask, GET_CHANNEL_MASK)?[0];
    let rld = payload(rld, GET_RLD)?[0];
    if rld > 1 {
        return Err(format!("板端返回非法 RLD 状态 {rld}"));
    }
    Ok(Settings::new(mode, enabled_mask, rld == 1)
        .map_err(|error| error.to_string())?
        .report())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn replies() -> [[u8; 20]; 4] {
        let mut replies = [GET_INFO, GET_DIAG, GET_CHANNEL_MASK, GET_RLD].map(|command| {
            let mut reply = [0; 20];
            reply[1] = command;
            reply
        });
        replies[0][6] = 8;
        replies[1][2] = 5;
        replies[2][2..5].copy_from_slice(&[0x81, b'I', 1]);
        replies[3][2..5].copy_from_slice(&[1, b'T', 1]);
        replies
    }

    #[test]
    fn commands_and_verified_readback_use_the_same_channel_and_mode_mapping() {
        for (index, mux) in [(0, 0x00), (1, 0x01), (2, 0x05)] {
            for rld_enabled in [false, true] {
                let settings = Settings::from_channels(
                    index,
                    &[true, false, false, false, false, false, false, true],
                    rld_enabled,
                )
                .unwrap();
                assert_eq!(
                    settings.commands(),
                    [[0x0A, mux], [0x0C, 0x81], [0x0E, rld_enabled.into()]]
                );
                let [info, mut diag, mask, mut rld] = replies();
                diag[2] = mux;
                rld[2] = rld_enabled.into();
                let report = decode_readback(&info, &diag, &mask, &rld).unwrap();
                assert_eq!(report.mode, index);
                assert_eq!(verify_report(&report, None), Ok(()));
                assert_eq!(verify_report(&report, Some(&settings)), Ok(()));
            }
        }
        assert_eq!(
            Settings::from_channels(5, &[true; 8], false),
            Err(SettingsError::InvalidMode)
        );
        assert_eq!(
            Settings::from_channels(0, &[false; 8], false),
            Err(SettingsError::EmptyMask)
        );
    }

    #[test]
    fn rejects_invalid_board_replies_before_reporting_verified_configuration() {
        for (reply_index, offset, value) in
            [(0, 6, 4), (0, 8, 0x10), (1, 2, 2), (2, 2, 0), (3, 2, 2)]
        {
            let mut data = replies();
            data[reply_index][offset] = value;
            let [info, diag, mask, rld] = data;
            assert!(decode_readback(&info, &diag, &mask, &rld).is_err());
        }
        let [info, diag, mask, mut rld] = replies();
        assert!(decode_readback(&info[..10], &diag, &mask, &rld).is_err());
        assert!(decode_readback(&info, &mask, &diag, &rld).is_err());
        rld[0] = 3;
        assert!(decode_readback(&info, &diag, &mask, &rld).is_err());
    }

    #[test]
    fn unsolicited_reports_and_requested_changes_have_separate_checks() {
        use VerificationError::*;
        let settings = Settings::new(InputMode::Test, 0x81, true).unwrap();
        let report = settings.report();
        let mut gains = report.gains;
        gains[7] = 24;
        for invalid in [
            FrontendConfig { mode: 3, ..report },
            FrontendConfig {
                reference: 2,
                ..report
            },
            FrontendConfig {
                enabled_mask: 0,
                ..report
            },
            FrontendConfig {
                bias_mask: 1,
                ..report
            },
            FrontendConfig {
                srb2_mask: 1,
                ..report
            },
            FrontendConfig { gains, ..report },
        ] {
            assert_eq!(verify_report(&invalid, None), Err(InvalidConfiguration));
        }
        assert_eq!(
            verify_report(
                &FrontendConfig {
                    verified: false,
                    ..report
                },
                None
            ),
            Err(Unverified)
        );
        for changed in [
            FrontendConfig { mode: 1, ..report },
            FrontendConfig {
                reference: 0,
                ..report
            },
            FrontendConfig {
                enabled_mask: 1,
                ..report
            },
        ] {
            assert_eq!(
                verify_report(&changed, Some(&settings)),
                Err(ReadbackMismatch)
            );
        }
    }
}

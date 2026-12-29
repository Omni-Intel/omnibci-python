//! Dual-limb (Left / Right) CH585F EMG Dongle configuration and anti-crosstalk validation.
//!
//! Each limb slot binds a dedicated Dongle serial port and an optional target
//! BLE peer address (`BlePeer`). When both Left and Right slots are active,
//! validation guarantees they use distinct USB ports and distinct target MACs
//! so two receivers never race or swap limbs.
use super::dongle::BlePeer;

/// Anatomical side for a dual-EMG rig.
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LimbSide {
    Left,
    Right,
}

impl LimbSide {
    pub fn opposite(self) -> Self {
        match self {
            Self::Left => Self::Right,
            Self::Right => Self::Left,
        }
    }

    pub fn channel_prefix(self) -> &'static str {
        match self {
            Self::Left => "L",
            Self::Right => "R",
        }
    }
}

/// Limb placement label configurable by the user (hand or arm).
#[derive(Clone, Copy, Debug, PartialEq, Eq, Hash, serde::Serialize, serde::Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum LimbSite {
    LeftHand,
    LeftArm,
    RightHand,
    RightArm,
}

impl LimbSite {
    pub fn side(self) -> LimbSide {
        match self {
            Self::LeftHand | Self::LeftArm => LimbSide::Left,
            Self::RightHand | Self::RightArm => LimbSide::Right,
        }
    }

    pub fn mirrored(self) -> Self {
        match self {
            Self::LeftHand => Self::RightHand,
            Self::LeftArm => Self::RightArm,
            Self::RightHand => Self::LeftHand,
            Self::RightArm => Self::LeftArm,
        }
    }

    pub fn label_zh(self) -> &'static str {
        match self {
            Self::LeftHand => "左手",
            Self::LeftArm => "左臂",
            Self::RightHand => "右手",
            Self::RightArm => "右臂",
        }
    }

    pub fn label_en(self) -> &'static str {
        match self {
            Self::LeftHand => "Left Hand",
            Self::LeftArm => "Left Arm",
            Self::RightHand => "Right Hand",
            Self::RightArm => "Right Arm",
        }
    }

    pub fn options_for(side: LimbSide) -> [Self; 2] {
        match side {
            LimbSide::Left => [Self::LeftHand, Self::LeftArm],
            LimbSide::Right => [Self::RightHand, Self::RightArm],
        }
    }
}

/// Binding of one EMG limb slot to a USB Dongle port and target wristband MAC.
#[derive(Clone, Debug, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct SlotBinding {
    pub side: LimbSide,
    pub site: LimbSite,
    pub port_name: String,
    pub target: Option<BlePeer>,
}

/// Persisted dual-EMG rig configuration for simultaneous Left/Right acquisition.
#[derive(Clone, Debug, Default, PartialEq, Eq, serde::Serialize, serde::Deserialize)]
pub struct DualRigConfig {
    pub left: Option<SlotBinding>,
    pub right: Option<SlotBinding>,
}

impl DualRigConfig {
    /// Validate that active slots never share a USB port or BLE wristband MAC.
    /// When both sides are configured, each side must bind an explicit target
    /// MAC so the two Dongles cannot race for the same wristband.
    pub fn validate(&self) -> Result<(), String> {
        if let Some(left) = &self.left {
            if left.side != LimbSide::Left || left.site.side() != LimbSide::Left {
                return Err("左侧槽位配置与左手/左臂标签不一致".into());
            }
            if left.port_name.trim().is_empty() {
                return Err("左侧槽位未选择 Dongle 串口".into());
            }
        }
        if let Some(right) = &self.right {
            if right.side != LimbSide::Right || right.site.side() != LimbSide::Right {
                return Err("右侧槽位配置与右手/右臂标签不一致".into());
            }
            if right.port_name.trim().is_empty() {
                return Err("右侧槽位未选择 Dongle 串口".into());
            }
        }
        if let (Some(left), Some(right)) = (&self.left, &self.right) {
            if left
                .port_name
                .trim()
                .eq_ignore_ascii_case(right.port_name.trim())
            {
                return Err(format!(
                    "左右槽位不能共用同一个 Dongle 串口（{}）",
                    left.port_name.trim()
                ));
            }
            match (left.target, right.target) {
                (Some(left_mac), Some(right_mac)) => {
                    if left_mac == right_mac {
                        return Err(format!(
                            "左右槽位不能绑定同一只 EMG 手环（{}）",
                            left_mac.mac_string()
                        ));
                    }
                }
                _ => {
                    return Err(
                        "同时连接两只 EMG 手环时，左右两侧都必须绑定各自的手环 MAC，防止两个 Dongle 互串"
                            .into(),
                    );
                }
            }
        }
        Ok(())
    }

    /// Swap the Left and Right hardware bindings (port + target MAC) while
    /// preserving each slot's anatomical side and hand/arm style.
    pub fn swap_sides(&mut self) {
        let old_left = self.left.take();
        let old_right = self.right.take();
        self.left = old_right.map(|mut binding| {
            binding.side = LimbSide::Left;
            binding.site = binding.site.mirrored();
            binding
        });
        self.right = old_left.map(|mut binding| {
            binding.side = LimbSide::Right;
            binding.site = binding.site.mirrored();
            binding
        });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn peer(last: u8) -> BlePeer {
        BlePeer {
            addr_type: 1,
            mac: [last, 0x22, 0x33, 0x44, 0x55, 0x66],
        }
    }

    #[test]
    fn dual_rig_validation_blocks_port_and_mac_conflicts() {
        let left = SlotBinding {
            side: LimbSide::Left,
            site: LimbSite::LeftArm,
            port_name: "COM3".into(),
            target: Some(peer(0x01)),
        };
        let right = SlotBinding {
            side: LimbSide::Right,
            site: LimbSite::RightArm,
            port_name: "COM4".into(),
            target: Some(peer(0x02)),
        };
        let mut rig = DualRigConfig {
            left: Some(left),
            right: Some(right),
        };
        assert_eq!(rig.validate(), Ok(()));

        rig.right.as_mut().unwrap().port_name = "com3".into();
        assert!(rig.validate().unwrap_err().contains("同一个 Dongle 串口"));

        rig.right.as_mut().unwrap().port_name = "COM4".into();
        rig.right.as_mut().unwrap().target = Some(peer(0x01));
        assert!(rig.validate().unwrap_err().contains("同一只 EMG 手环"));

        rig.right.as_mut().unwrap().target = None;
        assert!(rig.validate().unwrap_err().contains("防止两个 Dongle 互串"));

        rig.left = None;
        assert_eq!(rig.validate(), Ok(()));
    }

    #[test]
    fn swap_sides_exchanges_hardware_and_mirrors_sites() {
        let mut rig = DualRigConfig {
            left: Some(SlotBinding {
                side: LimbSide::Left,
                site: LimbSite::LeftHand,
                port_name: "COM3".into(),
                target: Some(peer(0xAA)),
            }),
            right: Some(SlotBinding {
                side: LimbSide::Right,
                site: LimbSite::RightArm,
                port_name: "COM7".into(),
                target: Some(peer(0xBB)),
            }),
        };
        rig.swap_sides();
        let left = rig.left.as_ref().unwrap();
        let right = rig.right.as_ref().unwrap();
        assert_eq!(left.side, LimbSide::Left);
        assert_eq!(left.site, LimbSite::LeftArm);
        assert_eq!(left.port_name, "COM7");
        assert_eq!(left.target, Some(peer(0xBB)));
        assert_eq!(right.side, LimbSide::Right);
        assert_eq!(right.site, LimbSite::RightHand);
        assert_eq!(right.port_name, "COM3");
        assert_eq!(right.target, Some(peer(0xAA)));
        assert_eq!(rig.validate(), Ok(()));
    }
}

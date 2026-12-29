//! CH585F + ADS1298 EMG-8CH BLE, USB Dongle, battery/IMU controls and managed sessions.
#![allow(dead_code)]

pub mod battery;
pub mod ble;
pub mod dongle;
pub mod dual;
pub mod frontend;
pub mod imu;
pub mod session;
pub mod transport;

pub use ble::{MixedV10Decoder, discover_ble, spawn_ble};
pub use dongle::{BlePeer, scan_boards as scan_dongle_boards, spawn_target as spawn_dongle_target};
pub use dual::DualRigConfig;
pub use session::Device as EmgCh585Device;

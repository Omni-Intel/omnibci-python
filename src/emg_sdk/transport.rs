//! Internal transport primitives for the CH585F EMG BLE and USB Dongle drivers.
use super::{battery, imu};
use crossbeam_channel::{Receiver, Sender};
use omnibci_sdk::{
    protocol::{EegFrame, FrontendConfig},
    transport::{DeviceInfo, DeviceMetadata},
};
use std::{fmt, sync::Arc, time::Instant};

#[derive(Clone, Debug, PartialEq, Eq)]
pub enum Command {
    Scan,
    Connect(String),
    Disconnect,
    Write(Vec<u8>),
    StopAndDrain,
    QueryDiagnostics,
    Shutdown,
}

#[derive(Clone, Debug)]
#[allow(clippy::large_enum_variant)]
pub enum Event {
    Devices(Vec<DeviceInfo>),
    Connected(String),
    Disconnected,
    SampleRate(usize),
    DeviceMetadata(DeviceMetadata),
    FrontendConfig(FrontendConfig),
    Started(Result<(), String>),
    Stopped(Result<(), String>),
    Frames(Vec<EegFrame>),
    DeviceDiagnostics(Result<String, String>),
    SerialMetrics {
        max_read_gap_ms: f64,
        reads: u64,
    },
    EmgBatteryStatus(Result<battery::Status, battery::Error>),
    EmgImuStatus {
        command: u8,
        result: Result<imu::Status, imu::Error>,
    },
    EmgImuStreamStatus(Result<(), String>),
    EmgImuSample {
        sample: imu::RawSample,
        received_at: Instant,
    },
    EmgMagneticSample {
        result: Result<imu::MagneticSample, imu::Error>,
        received_at: Instant,
    },
    Info(String),
    Error(String),
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum DeliveryError {
    Full,
    Closed,
}

impl fmt::Display for DeliveryError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        match self {
            Self::Full => f.write_str("Full"),
            Self::Closed => f.write_str("Closed"),
        }
    }
}

#[derive(Clone)]
pub struct EventSink(Arc<dyn Fn(Event) -> Result<(), DeliveryError> + Send + Sync>);

impl EventSink {
    pub fn new(
        handler: impl Fn(Event) -> Result<(), DeliveryError> + Send + Sync + 'static,
    ) -> Self {
        Self(Arc::new(handler))
    }

    pub fn send(&self, event: Event) -> Result<(), DeliveryError> {
        (self.0)(event)
    }
}

pub struct Transport {
    pub command: Sender<Command>,
    pub events: Receiver<Event>,
}

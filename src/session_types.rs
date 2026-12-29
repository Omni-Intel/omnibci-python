//! Shared session error, sample batch and snapshot types across EEG and EMG backends.

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
pub(crate) use omnibci_sdk::session::{Error, Samples};

#[cfg(all(feature = "emg8", not(any(feature = "eeg8", feature = "eeg32"))))]
pub(crate) use fallback::{Error, Samples};

#[cfg(all(feature = "emg8", any(feature = "eeg8", feature = "eeg32")))]
pub(crate) use omnibci_sdk::session::{Result, Snapshot, State};

#[cfg(all(feature = "emg8", not(any(feature = "eeg8", feature = "eeg32"))))]
pub(crate) use fallback::{Result, Snapshot, State};

#[cfg(all(feature = "emg8", not(any(feature = "eeg8", feature = "eeg32"))))]
mod fallback {
    use omnibci_sdk::{
        protocol::{EegFrame, FrontendConfig, ReliableMetrics},
        transport::DeviceMetadata,
    };
    use std::time::Instant;

    #[derive(Clone, Debug, PartialEq, Eq)]
    pub(crate) enum Error {
        InvalidState,
        InvalidConfig(String),
        Timeout,
        Disconnected,
        Overflow,
        Transport(String),
        WorkerPanicked,
    }

    impl std::fmt::Display for Error {
        fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
            write!(f, "{self:?}")
        }
    }

    impl std::error::Error for Error {}

    pub(crate) type Result<T> = std::result::Result<T, Error>;

    #[derive(Clone, Copy, Debug, PartialEq, Eq)]
    pub(crate) enum State {
        Connecting,
        Ready,
        Starting,
        Streaming,
        Stopping,
        Closed,
        Faulted,
    }

    #[derive(Clone, Debug)]
    pub(crate) struct Snapshot {
        pub(crate) state: State,
        pub(crate) metadata: Option<DeviceMetadata>,
        pub(crate) config: Option<FrontendConfig>,
        pub(crate) sample_rate_hz: usize,
        pub(crate) generation: u64,
        pub(crate) samples: u64,
        pub(crate) missing_samples: u64,
        pub(crate) crc_errors: u64,
        pub(crate) ble: ReliableMetrics,
        pub(crate) error: Option<Error>,
    }

    impl Default for Snapshot {
        fn default() -> Self {
            Self {
                state: State::Connecting,
                metadata: None,
                config: None,
                sample_rate_hz: 1000,
                generation: 0,
                samples: 0,
                missing_samples: 0,
                crc_errors: 0,
                ble: Default::default(),
                error: None,
            }
        }
    }

    #[derive(Clone, Debug)]
    pub(crate) struct Samples {
        pub(crate) generation: u64,
        pub(crate) frames: Vec<EegFrame>,
        pub(crate) sample_indices: Vec<u64>,
        pub(crate) received_at: Instant,
        pub(crate) sample_rate_hz: usize,
    }
}

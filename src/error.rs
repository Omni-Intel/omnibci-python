//! All extensions must raise the same exception classes, owned by Python.
use pyo3::import_exception;

import_exception!(omnibci, TransportError);

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
pub(crate) use session::*;

#[cfg(any(feature = "eeg8", feature = "eeg32"))]
mod session {
    use super::TransportError;
    use omnibci_sdk::montage::MontageError;
    use omnibci_sdk::session::Error;
    use pyo3::{PyErr, import_exception};

    import_exception!(omnibci, DeviceTimeoutError);
    import_exception!(omnibci, InvalidStateError);
    import_exception!(omnibci, ConfigurationError);
    import_exception!(omnibci, ChannelNotFoundError);
    import_exception!(omnibci, AmbiguousChannelError);
    import_exception!(omnibci, DisconnectedError);
    import_exception!(omnibci, BufferOverflowError);

    pub(crate) fn map_error(error: Error) -> PyErr {
        let message = error.to_string();
        match error {
            Error::Timeout => DeviceTimeoutError::new_err(message),
            Error::InvalidState => InvalidStateError::new_err(message),
            Error::InvalidConfig(_) => ConfigurationError::new_err(message),
            Error::Disconnected => DisconnectedError::new_err(message),
            Error::Overflow => BufferOverflowError::new_err(message),
            Error::Transport(_) | Error::WorkerPanicked => TransportError::new_err(message),
        }
    }

    pub(crate) fn map_montage_error(error: MontageError) -> PyErr {
        let message = error.to_string();
        match error {
            MontageError::Busy(_) => InvalidStateError::new_err(message),
            MontageError::ChannelNotFound(_) | MontageError::PhysicalChannelNotFound(_) => {
                ChannelNotFoundError::new_err(message)
            }
            MontageError::AmbiguousChannel { .. } => AmbiguousChannelError::new_err(message),
            MontageError::Validation(_)
            | MontageError::InvalidTopology(_)
            | MontageError::UnknownMontage(_)
            | MontageError::IncompatibleTopology { .. }
            | MontageError::DuplicateBuiltInId(_)
            | MontageError::FeatureDisabled(_) => ConfigurationError::new_err(message),
        }
    }
}

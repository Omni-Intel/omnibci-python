//! Translate SDK failures to the exception hierarchy exposed by _native.
use omnibci_sdk::session::Error;
use pyo3::{create_exception, prelude::*};

create_exception!(_native, OmniBCIError, pyo3::exceptions::PyException);
create_exception!(_native, DeviceTimeoutError, OmniBCIError);
create_exception!(_native, InvalidStateError, OmniBCIError);
create_exception!(_native, ConfigurationError, OmniBCIError);
create_exception!(_native, DisconnectedError, OmniBCIError);
create_exception!(_native, BufferOverflowError, OmniBCIError);
create_exception!(_native, TransportError, OmniBCIError);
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

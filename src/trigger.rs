//! Python ownership wrapper for the shared SDK serial trigger controller.
use omnibci_sdk::trigger::TriggerController;
use pyo3::prelude::*;
use std::sync::Mutex;

#[pyclass(frozen, module = "_omnibci_trigger")]
pub(crate) struct NativeTriggerController {
    controller: Mutex<TriggerController>,
    baud_rate: u32,
}

#[pymethods]
impl NativeTriggerController {
    #[staticmethod]
    #[pyo3(signature = (port, timeout, baud_rate=omnibci_sdk::trigger::DEFAULT_BAUD_RATE))]
    fn connect(py: Python<'_>, port: String, timeout: f64, baud_rate: u32) -> PyResult<Self> {
        if baud_rate == 0 {
            return Err(pyo3::exceptions::PyValueError::new_err(
                "baud_rate must be greater than zero",
            ));
        }
        let timeout = crate::duration(timeout)?;
        let controller = py
            .detach(|| TriggerController::connect_with_baud(&port, baud_rate, timeout))
            .map_err(|e| crate::error::TransportError::new_err(e.to_string()))?;
        Ok(Self {
            controller: Mutex::new(controller),
            baud_rate,
        })
    }
    #[staticmethod]
    fn available_ports(py: Python<'_>) -> PyResult<Vec<String>> {
        py.detach(TriggerController::available_ports)
            .map_err(|e| crate::error::TransportError::new_err(e.to_string()))
    }
    fn send(&self, py: Python<'_>, code: u16) -> PyResult<()> {
        if code > 255 {
            return Err(pyo3::exceptions::PyValueError::new_err(
                "code must be in [0, 255]",
            ));
        }
        py.detach(|| {
            self.controller
                .lock()
                .map_err(|_| crate::error::TransportError::new_err("trigger lock poisoned"))?
                .send_code(code)
                .map_err(|e| crate::error::TransportError::new_err(e.to_string()))
        })
    }
    fn close(&self, py: Python<'_>) -> PyResult<()> {
        py.detach(|| {
            self.controller
                .lock()
                .map_err(|_| crate::error::TransportError::new_err("trigger lock poisoned"))?
                .close();
            Ok(())
        })
    }
    fn is_open(&self) -> PyResult<bool> {
        Ok(self
            .controller
            .lock()
            .map_err(|_| crate::error::TransportError::new_err("trigger lock poisoned"))?
            .is_open())
    }
    fn baud_rate(&self) -> u32 {
        self.baud_rate
    }
}

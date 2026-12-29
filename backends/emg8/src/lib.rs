use pyo3::prelude::*;

#[pymodule]
fn _omnibci_emg8(m: &Bound<'_, PyModule>) -> PyResult<()> {
    omnibci_python::register_emg8(m)
}

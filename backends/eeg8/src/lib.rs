use pyo3::prelude::*;

#[pymodule]
fn _omnibci_eeg8(m: &Bound<'_, PyModule>) -> PyResult<()> {
    omnibci_python::register_eeg8(m)
}

use pyo3::prelude::*;

#[pymodule]
fn _omnibci_trigger(m: &Bound<'_, PyModule>) -> PyResult<()> {
    omnibci_python::register_trigger(m)
}

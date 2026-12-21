"""Contract between the public API, lazy adapter and native wheels."""

import importlib
import json
import pickle
from types import SimpleNamespace

import omnibci as o
import pytest

from .helpers.devices import FakeDevice


@pytest.mark.parametrize(
    ("kind", "legacy", "width"),
    [(o.DeviceType.EEG8, "esp32", 8), (o.DeviceType.EEG32, "stm32", 32)],
)
def test_family_names_and_legacy_inputs(monkeypatch, kind, legacy, width):
    calls = []
    monkeypatch.setattr(o._native, "serial_ports", lambda name: [f"port-{name}"])
    monkeypatch.setattr(
        o._native.NativeDevice, "connect", lambda *args: calls.append(args)
    )
    for name in (kind, kind.value, legacy):
        (info,) = o.Board.discover(device_type=name)
        assert info.device_type is kind
        assert info.endpoint == f"serial://port-{kind}"
        o.Board.connect(info, device_type=legacy)
        assert calls[-1] == (info.endpoint, 15.0, kind)
        assert o.decode_frames(b"", device_type=name).eeg_uv.shape == (0, width)
        assert o.has_backend(name)
    assert o.Board.discover()[0].device_type is o.DeviceType.EEG8
    assert pickle.loads(pickle.dumps(info)) == info


@pytest.mark.parametrize(
    ("kind", "hardware", "mcu", "model"),
    [
        ("eeg8", "ESP32-C3+ADS1299", "ESP32-C3", None),
        ("eeg8", "ESP32-C3+ADS1299 EEG-8-V2", "ESP32-C3", "EEG-8-V2"),
        ("eeg32", "STM32H563 / ADS1299 32ch · E73 nRF52840", "STM32H563", None),
        ("eeg32", "unreported", None, None),
    ],
)
def test_board_identity_uses_reported_facts(monkeypatch, kind, hardware, mcu, model):
    device = FakeDevice()
    data = json.loads(device.snapshot_json())
    data["config"] = None
    data["metadata"]["hardware"] = hardware
    if kind == "eeg32":
        data["metadata"]["stm32"] = {"version": "32.1.0"}
    monkeypatch.setattr(device, "snapshot_json", lambda: json.dumps(data))
    info = o.Board(device, kind).info
    assert info.device_type == kind
    assert info.mcu == mcu
    assert info.model == model
    assert info.firmware_version == ("32.1.0" if kind == "eeg32" else "1")


@pytest.mark.parametrize(("name", "other"), [("eeg8", "eeg32"), ("eeg32", "eeg8")])
def test_extensions_are_independent_and_share_exception_types(name, other):
    ext = importlib.import_module("_omnibci_" + name)
    assert ext.SDK_REVISION == o.SDK_REVISION
    assert ext.SDK_VERSION == o.SDK_VERSION
    assert ext.__version__ == o.__version__
    with pytest.raises(o.ConfigurationError) as exc:
        ext.decode_frames(b"", [], name)
    assert type(exc.value) is o.ConfigurationError
    assert isinstance(exc.value, o.OmniBCIError)
    with pytest.raises(ValueError, match="backend"):
        ext.decode_frames(b"", [], other)
    assert hasattr(ext, "decode_triggers_json") == (name == "eeg32")
    assert hasattr(ext, "discover_dongles_json") == (name == "eeg32")
    assert hasattr(ext.NativeDevice, "scan_impedance_esp32") == (name == "eeg8")
    assert not hasattr(ext, "NativeTriggerController")


def test_standalone_trigger_is_not_an_acquisition_backend():
    import _omnibci_trigger as ext

    assert not hasattr(ext, "NativeDevice")
    assert not hasattr(ext, "decode_frames")
    assert ext.__version__ == o.__version__
    with pytest.raises(ValueError, match="device_type"):
        o.Board.connect("serial://unused", device_type="trigger")
    with pytest.raises(o.ConfigurationError, match="EEG-32"):
        o.Board(FakeDevice()).read_triggers()


def test_unknown_backend_does_not_import_arbitrary_modules():
    assert not o.has_backend("all")
    assert not o.has_backend("eeg64")
    assert not o.has_backend("importlib")


@pytest.mark.parametrize(
    ("name", "call"),
    [
        ("eeg8", lambda: o.Board.connect("serial://unused")),
        ("eeg8", lambda: o.Board.discover(transport="ble")),
        ("eeg8", lambda: o.decode_frames(b"")),
        ("eeg32", lambda: o.Board.connect("serial://unused", device_type="stm32")),
        ("eeg32", lambda: o.Board.discover_dongles()),
        ("eeg32", lambda: o.decode_frames(b"", device_type="eeg32")),
        ("eeg32", lambda: o.decode_triggers(b"")),
        ("trigger", lambda: o.TriggerController.connect("unused")),
    ],
)
def test_missing_backend_points_to_matching_extra(monkeypatch, name, call):
    def missing(module):
        raise ModuleNotFoundError(name=module)

    monkeypatch.setattr(o._native, "import_module", missing)
    with pytest.raises(o.BackendNotInstalledError) as exc:
        call()
    assert f'pip install "omnibci[{name}]=={o.__version__}"' in str(exc.value)


def test_loader_keeps_dependency_failure(monkeypatch):
    def broken(name):
        raise ModuleNotFoundError("internal driver dependency", name="other")

    monkeypatch.setattr(o._native, "import_module", broken)
    with pytest.raises(ModuleNotFoundError, match="internal driver dependency"):
        o.decode_triggers(b"")


def test_loader_rejects_mismatched_wheels(monkeypatch):
    monkeypatch.setattr(
        o._native, "import_module", lambda name: SimpleNamespace(__version__="0.0.1")
    )
    with pytest.raises(ImportError, match=r"omnibci\[eeg8\]"):
        o.decode_frames(b"")

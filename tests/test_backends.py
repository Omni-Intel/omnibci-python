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
    [
        (o.DeviceType.EEG8, "esp32", 8),
        (o.DeviceType.EEG32, "stm32", 32),
        (o.DeviceType.EMG8, "emg", 8),
    ],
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
    "legacy, kind",
    [
        ("esp32", o.DeviceType.EEG8),
        ("stm32", o.DeviceType.EEG32),
        ("emg", o.DeviceType.EMG8),
    ],
)
def test_unpickle_legacy_device_info(legacy, kind):
    device = o.DeviceInfo("port", "board", "serial", "port", device_type=kind)
    # Reproduce the plain string stored by 0.3.x before DeviceType existed.
    object.__setattr__(device, "device_type", legacy)
    restored = pickle.loads(pickle.dumps(device))
    assert restored.device_type is kind
    assert restored == o.DeviceInfo("port", "board", "serial", "port", device_type=kind)


@pytest.mark.parametrize(
    ("kind", "hardware", "mcu", "model"),
    [
        ("eeg8", "ESP32-C3+ADS1299", "ESP32-C3", None),
        ("eeg8", "ESP32-C3+ADS1299 EEG-8-V2", "ESP32-C3", "EEG-8-V2"),
        ("eeg32", "STM32H563 / ADS1299 32ch · E73 nRF52840", "STM32H563", None),
        ("eeg32", "unreported", None, None),
        ("emg8", "CH585F + ADS1298 (ID 0x92)", "CH585F", None),
        ("emg8", "CH585F EMG-8CH-V3", "CH585F", "EMG-8CH-V3"),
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


@pytest.mark.parametrize(
    ("name", "other"),
    [("eeg8", "eeg32"), ("eeg32", "eeg8"), ("emg8", "eeg8")],
)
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
    assert hasattr(ext, "list_dongles_json") == (name == "eeg32")
    assert hasattr(ext, "discover_dongles_json") == (name == "eeg32")
    assert hasattr(ext, "inspect_radio_json") == (name == "eeg32")
    assert hasattr(ext, "set_usb_rate_pilot_json") == (name == "eeg32")
    assert hasattr(ext, "read_radio_rate_json") == (name == "eeg32")
    assert hasattr(ext, "set_radio_rate_pilot_json") == (name == "eeg32")
    assert hasattr(ext, "capture_usb_stream_pilot_json") == (name == "eeg32")
    assert hasattr(ext, "capture_radio_stream_pilot_json") == (name == "eeg32")
    assert hasattr(ext, "scan_emg_dongle_json") == (name == "emg8")
    assert hasattr(ext, "decode_emg_battery_json") == (name == "emg8")
    assert hasattr(ext, "validate_dual_emg_rig_json") == (name == "emg8")
    assert hasattr(ext, "inspect_usb_json")
    assert hasattr(ext, "inspect_odmx_tcp_json")
    assert hasattr(ext, "rk3506_record_cycle_json")
    assert hasattr(ext, "decode_band_imu_status_json")
    assert hasattr(ext, "decode_band_imu_packets_json")
    assert hasattr(ext, "inspect_odmx_maintenance_json")
    assert hasattr(ext, "export_odmx_log_json")
    assert hasattr(ext, "list_odmx_records_json")
    assert hasattr(ext, "export_odmx_record_json")
    assert hasattr(ext, "check_odmp_manifest_file_json")
    assert hasattr(ext, "evaluate_odmp_boot_report_json")
    assert hasattr(ext.NativeDevice, "scan_impedance_esp32") == (name == "eeg8")
    assert hasattr(ext.NativeDevice, "emg_battery_json") == (name == "emg8")
    assert not hasattr(ext, "NativeTriggerController")


def test_standalone_trigger_is_not_an_acquisition_backend():
    import _omnibci_trigger as ext

    assert not hasattr(ext, "NativeDevice")
    assert not hasattr(ext, "decode_frames")
    assert not hasattr(ext, "inspect_usb_json")
    assert not hasattr(ext, "inspect_odmx_tcp_json")
    assert not hasattr(ext, "check_odmp_manifest_file_json")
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
        (
            "eeg8",
            lambda: o.Board.inspect_usb(
                "COM3", device_type="eeg8", controlled_start=True
            ),
        ),
        ("eeg8", lambda: o.decode_frames(b"")),
        ("eeg32", lambda: o.Board.connect("serial://unused", device_type="stm32")),
        ("eeg32", lambda: o.Board.list_dongles()),
        ("eeg32", lambda: o.Board.discover_dongles()),
        (
            "eeg32",
            lambda: o.Board.inspect_usb(
                "COM3", device_type="eeg32", controlled_start=True
            ),
        ),
        (
            "eeg32",
            lambda: o.Board.inspect_radio(
                "COM3", transport="esb", peer="0102030405060708"
            ),
        ),
        (
            "eeg32",
            lambda: o.Board.set_usb_rate_pilot(
                "COM3",
                expected_uid="11" * 16,
                expected_sps=250,
                new_sps=500,
                controlled_start=True,
                qualified_pilot=True,
            ),
        ),
        (
            "eeg32",
            lambda: o.Board.read_radio_rate(
                "COM3", transport="esb", peer="0102030405060708"
            ),
        ),
        (
            "eeg32",
            lambda: o.Board.set_radio_rate_pilot(
                "COM3",
                transport="esb",
                peer="0102030405060708",
                expected_uid="11" * 16,
                expected_sps=250,
                new_sps=500,
                qualified_pilot=True,
            ),
        ),
        (
            "eeg32",
            lambda: o.Board.capture_usb_stream_pilot(
                "COM3",
                expected_uid="11" * 16,
                controlled_start=True,
                qualified_pilot=True,
            ),
        ),
        (
            "eeg32",
            lambda: o.Board.capture_radio_stream_pilot(
                "COM3",
                transport="esb",
                peer="0102030405060708",
                expected_uid="11" * 16,
                qualified_pilot=True,
            ),
        ),
        ("eeg32", lambda: o.decode_frames(b"", device_type="eeg32")),
        ("eeg32", lambda: o.decode_triggers(b"")),
        ("emg8", lambda: o.Board.connect("serial://COM5", device_type="emg")),
        ("emg8", lambda: o.Board.scan_emg_dongle("COM5")),
        ("emg8", lambda: o.decode_frames(b"", device_type="emg8")),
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


def test_shared_m5_m6_helpers_require_any_acquisition_backend(monkeypatch):
    monkeypatch.setattr(o._native, "has_backend", lambda _name: False)
    monkeypatch.delitem(o._native.sys.modules, "_omnibci_eeg8", raising=False)
    monkeypatch.delitem(o._native.sys.modules, "_omnibci_eeg32", raising=False)
    monkeypatch.delitem(o._native.sys.modules, "_omnibci_emg8", raising=False)
    for call in (
        lambda: o.Board.inspect_odmx_tcp("127.0.0.1", 46105),
        lambda: o.Board.rk3506_record_cycle("127.0.0.1", 46105, expected_uid="11" * 16),
        lambda: o.decode_band_imu_status(0x13, b"\x00" * 20),
        lambda: o.decode_band_imu_packets(1, 8, 1000, []),
        lambda: o.inspect_odmx_maintenance("127.0.0.1", 46105),
        lambda: o.export_odmx_log(
            "127.0.0.1", 46105, expected_uid="11" * 16, local_authorized=True
        ),
        lambda: o.list_odmx_records(
            "127.0.0.1",
            46105,
            expected_uid="11" * 16,
            local_authorized=True,
            confidential_channel=True,
        ),
        lambda: o.export_odmx_record(
            "127.0.0.1",
            46105,
            expected_uid="11" * 16,
            record_id_hex="22" * 16,
            local_authorized=True,
            confidential_channel=True,
        ),
        lambda: o.check_odmp_manifest_file(b"", b""),
        lambda: o.evaluate_odmp_boot_report(
            b"",
            target=3,
            original_uid="11" * 16,
            previous_boot=1,
            job_id_hex="22" * 16,
            expected_slot=0,
            through_bridge=False,
            info_40=b"",
            boot_report_96=b"",
        ),
    ):
        with pytest.raises(o.BackendNotInstalledError) as exc:
            call()
        assert f"omnibci[eeg8]=={o.__version__}" in str(exc.value)
        assert f"omnibci[eeg32]=={o.__version__}" in str(exc.value)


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

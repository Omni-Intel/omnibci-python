"""Check applications and pickles that refer to the original API module."""

import inspect
import pickle
import typing

import omnibci
import omnibci.api
import pytest

PUBLIC_NAMES = (
    "Board",
    "ComponentFirmware",
    "DeviceInfo",
    "DeviceMetadata",
    "DongleBoardInfo",
    "DongleInfo",
    "FrontendConfig",
    "ImpedanceResult",
    "ImpedanceScanResult",
    "SampleBatch",
    "Snapshot",
    "Stm32Config",
    "TriggerEvent",
    "TriggerTiming",
    "decode_frames",
    "decode_triggers",
    "PartialReadError",
)


@pytest.mark.parametrize("name", PUBLIC_NAMES)
def test_public_exports_and_legacy_pickle_global(name: str) -> None:
    obj = getattr(omnibci, name)
    assert obj is getattr(omnibci.api, name)
    # Protocol 0 GLOBAL opcode followed by the original module and name.
    legacy_global = f"comnibci.api\n{name}\n.".encode("ascii")
    assert pickle.loads(legacy_global) is obj


@pytest.mark.parametrize(
    "cls", (omnibci.FrontendConfig, omnibci.Stm32Config, omnibci.EmgConfig)
)
def test_default_config_pickle_roundtrip(cls: type) -> None:
    obj = cls()
    restored = pickle.loads(pickle.dumps(obj))
    assert type(restored) is cls
    assert restored == obj


def test_board_public_method_type_hints_resolve() -> None:
    for name, member in inspect.getmembers(omnibci.Board):
        if name.startswith("_"):
            continue
        if isinstance(member, property):
            member = member.fget
        if inspect.isfunction(member) or inspect.ismethod(member):
            assert "return" in typing.get_type_hints(member), name

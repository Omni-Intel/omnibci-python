"""No live endpoints. Exercise the Python/native discovery boundary."""

import json
import pickle

import omnibci as o
import pytest


def test_inspection_preserves_identity_and_three_states(monkeypatch):
    uid = "000102030405060708090A0B0C0D0E0F"

    def snapshot(port, family, confirmed, features, timeout):
        assert (port, family, confirmed, features, timeout) == (
            "test",
            "stm32-ad1",
            True,
            [18, 19, 0x8000],
            3.0,
        )
        return json.dumps(
            {
                "port": port,
                "legacy_only": False,
                "uid": uid,
                "persistent": True,
                "vendor_id": 0x0181,
                "product_id": 0xE032,
                "board_id": 0x0202,
                "board_source": 1,
                "revision_source": 0,
                "generation": str(2**53 + 1),
                "boot_id": str(2**64 - 1),
                "path_id": 7,
                "features": [
                    {"id": 18, "supported": True, "parameters": [1, 1, 1, 0]},
                    {"id": 19, "supported": False},
                    {"id": 0x8000, "supported": None},
                ],
                "unavailable": [[5, 0x8000, 11]],
            }
        )

    monkeypatch.setattr(o._native, "inspect_usb_json", snapshot)
    result = o.Board.inspect_usb(
        "test",
        device_type="eeg32",
        controlled_start=True,
        ad1_whitelisted=True,
        features=[18, 19, 18, 0x8000],
    )
    assert result.uid == uid and result.revision is None
    assert (result.generation, result.boot_id) == (2**53 + 1, 2**64 - 1)
    assert result.supports(18) is True and result.supports(19) is False
    assert result.features[0].parameters == bytes((1, 1, 1, 0))
    assert result.supports(0x8000) is None and result.supports(2) is None
    assert result.unavailable == ((5, 0x8000, 11),)
    assert pickle.loads(pickle.dumps(result)) == result


def test_legacy_does_not_infer_features(monkeypatch):
    def legacy(port, family, *args):
        assert family == "esp32"
        return json.dumps({"port": port, "legacy_only": True})

    monkeypatch.setattr(o._native, "inspect_usb_json", legacy)
    result = o.Board.inspect_usb("test", device_type="eeg8", controlled_start=True)
    assert result.legacy_only and result.uid is None and result.supports(18) is None


@pytest.mark.parametrize(
    "kwargs",
    [
        {"controlled_start": False},
        {"controlled_start": 1},
        {"device_type": "unknown"},
        {"ad1_whitelisted": True},
        {"features": [True]},
        {"features": [65535]},
        {"features": range(129)},
        {"timeout": float("nan")},
    ],
)
def test_reject_before_io(monkeypatch, kwargs):
    monkeypatch.setattr(
        o._native, "inspect_usb_json", lambda *_: pytest.fail("unexpected probe")
    )
    options = {"device_type": "esp32", "controlled_start": True, **kwargs}
    with pytest.raises(ValueError):
        o.Board.inspect_usb("test", **options)


@pytest.mark.parametrize(
    "field, value",
    [
        ("uid", "12"),
        ("uid", "0" * 32),
        ("boot_id", str(2**64)),
        ("boot_id", 2**53 + 1),
    ],
)
def test_corrupt_observations_fail_closed(monkeypatch, field, value):
    monkeypatch.setattr(
        o._native,
        "inspect_usb_json",
        lambda *_: json.dumps({"port": "test", "legacy_only": False, field: value}),
    )
    with pytest.raises(ValueError):
        o.Board.inspect_usb("test", device_type="stm32", controlled_start=True)


def test_native_confirmation_is_not_just_a_python_guard():
    with pytest.raises(ValueError):
        o._native.inspect_usb_json("test", "stm32", False, [], 0.1)

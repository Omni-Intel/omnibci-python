"""No live endpoints. Exercise the Python/native radio inspection boundary."""

import copy
import json
import pickle

import omnibci as o
import pytest
from omnibci.inspection import _target as parse_target

BOARD_UID = "000102030405060708090A0B0C0D0E0F"
BRIDGE_UID = "00112233445566778899AABBCCDDEEFF"
RECEIVER_UID = "0F0E0D0C0B0A09080706050403020100"
PEER = "0011223344556677"
GEN = 2**53 + 1
BOOT = 2**64 - 1
_OMIT = object()


def _target(
    port="COM9",
    target=0,
    *,
    link=3,
    uid=BOARD_UID,
    persistent=True,
    generation=str(GEN),
    boot_id=str(BOOT),
    complete=True,
    features=(),
    unavailable=(),
    effective_rates=_OMIT,
):
    is_board = target == 0
    row = {
        "port": port,
        "legacy_only": False,
        "target": target,
        "vendor_id": 0x0181 if is_board else None,
        "product_id": 0xE032 if is_board else None,
        "board_id": 0x0202 if is_board else None,
        "board_source": 1 if is_board else None,
        "revision": None,
        "revision_source": 0 if is_board else None,
        "record_invalid": False,
        "uid": uid,
        "persistent": persistent,
        "generation": generation,
        "link": link,
        "boot_id": boot_id,
        "path_id": 7,
        "features": list(features),
        "unavailable": [list(item) for item in unavailable],
        "complete": complete,
    }
    if effective_rates is not _OMIT:
        row["effective_rates"] = effective_rates
    return row


def _payload(
    *,
    transport="esb",
    key="COM9",
    peer=PEER,
    generation=str(GEN),
    complete=True,
    targets=None,
):
    if targets is None:
        link, ids = (3, (0, 2, 3)) if transport == "esb" else (2, (0, 2))
        targets = [
            _target(
                key, t, link=link, uid={0: BOARD_UID, 2: BRIDGE_UID, 3: RECEIVER_UID}[t]
            )
            for t in ids
        ]
    return json.dumps(
        {
            "transport": transport,
            "key": key,
            "peer": peer,
            "generation": generation,
            "complete": complete,
            "targets": targets,
        }
    )


@pytest.mark.parametrize(
    "transport, link, key, peer, target_ids",
    [
        ("esb", 3, "COM9", PEER, (0, 2, 3)),
        ("ble", 2, "ble:e73", None, (0, 2)),
    ],
)
def test_complete_paths_preserve_identity_features_and_pickle(
    monkeypatch, transport, link, key, peer, target_ids
):
    features = [
        {"id": 18, "supported": True, "parameters": [1, 1, 1, 0]},
        {"id": 19, "supported": False},
        {"id": 0x8000, "supported": None},
    ]

    def snapshot(t, k, p, f, timeout):
        assert (t, k, p, f, timeout) == (transport, key, peer, [18, 19, 0x8000], 15.0)
        targets = [
            _target(
                key,
                tid,
                link=link,
                uid={0: BOARD_UID, 2: BRIDGE_UID, 3: RECEIVER_UID}[tid],
                features=features if tid == 0 else (),
                unavailable=((5, 0x8000, 11),) if tid == 0 else (),
            )
            for tid in target_ids
        ]
        return _payload(transport=transport, key=key, peer=PEER, targets=targets)

    monkeypatch.setattr(o._native, "inspect_radio_json", snapshot)
    result = o.Board.inspect_radio(
        key, transport=transport, peer=peer, features=[18, 19, 18, 0x8000]
    )
    assert (
        result.complete is True
        and result.transport == transport
        and result.peer == PEER
    )
    assert result.board_uid == BOARD_UID and result.board.link == link
    assert tuple(t.target for t in result.targets) == target_ids
    assert result.targets[1].uid == BRIDGE_UID and result.targets[1].board_uid is None
    assert (result.generation, result.board.generation, result.board.boot_id) == (
        GEN,
        GEN,
        BOOT,
    )
    assert result.supports(18) is True and result.supports(19) is False
    assert result.board.features[0].parameters == bytes((1, 1, 1, 0))
    assert result.supports(0x8000) is None and result.supports(2) is None
    assert result.board.unavailable == ((5, 0x8000, 11),)
    assert pickle.loads(pickle.dumps(result)) == result


def test_cross_link_same_board_uid(monkeypatch):
    monkeypatch.setattr(
        o._native,
        "inspect_radio_json",
        lambda t, k, p, f, timeout: _payload(transport=t, key=k, peer=PEER),
    )
    esb = o.Board.inspect_radio("COM9", transport="esb", peer=PEER)
    ble = o.Board.inspect_radio("ble:e73", transport="ble")
    monkeypatch.setattr(
        o._native, "inspect_usb_json", lambda *_: json.dumps(_target("COM4", link=1))
    )
    usb = o.Board.inspect_usb(
        "COM4", device_type="eeg32", controlled_start=True, ad1_whitelisted=True
    )
    assert isinstance(usb, o.UsbInspection)
    assert usb.board_uid == esb.board_uid == ble.board_uid == BOARD_UID
    assert esb.board.link == 3 and ble.board.link == 2


@pytest.mark.parametrize(
    "targets, expected_board_uid, expected_support",
    [
        (
            [
                _target(
                    "COM9", 0, complete=False, features=[{"id": 18, "supported": True}]
                ),
                _target("COM9", 2, uid=BRIDGE_UID, complete=False),
            ],
            BOARD_UID,
            True,
        ),
        ([], None, None),
        ([_target("COM9", 2, uid=BRIDGE_UID, complete=False)], None, None),
    ],
)
def test_partial_esb_no_board_and_bridge_only(
    monkeypatch, targets, expected_board_uid, expected_support
):
    monkeypatch.setattr(
        o._native,
        "inspect_radio_json",
        lambda *_: _payload(complete=False, targets=targets),
    )
    result = o.Board.inspect_radio("COM9", transport="esb", peer=PEER, features=[18])
    assert result.complete is False and result.board_uid == expected_board_uid
    assert result.supports(18) is expected_support


@pytest.mark.parametrize(
    "key, kwargs",
    [
        ("wlan0", {"transport": "wifi", "peer": PEER}),
        ("COM9", {"transport": "esb"}),
        ("COM9", {"transport": "esb", "peer": None}),
        ("COM9", {"transport": "esb", "peer": "0" * 16}),
        ("COM9", {"transport": "esb", "peer": "F" * 16}),
        ("COM9", {"transport": "esb", "peer": "1234"}),
        ("   ", {"transport": "esb", "peer": PEER}),
        ("COM9", {"transport": "esb", "peer": PEER, "features": [True]}),
        ("COM9", {"transport": "esb", "peer": PEER, "features": [65535]}),
        ("COM9", {"transport": "esb", "peer": PEER, "features": range(129)}),
        ("COM9", {"transport": "esb", "peer": PEER, "timeout": float("nan")}),
    ],
)
def test_reject_before_io(monkeypatch, key, kwargs):
    monkeypatch.setattr(
        o._native, "inspect_radio_json", lambda *_: pytest.fail("unexpected probe")
    )
    with pytest.raises(ValueError):
        o.Board.inspect_radio(key, **kwargs)


@pytest.mark.parametrize(
    "override",
    [
        {"complete": True, "targets": []},
        {
            "targets": [
                _target(),
                _target(target=1, uid=BRIDGE_UID),
                _target(target=3, uid=RECEIVER_UID),
            ]
        },
        {"targets": [_target(), _target(target=2, uid=BRIDGE_UID)]},
        {"complete": True, "targets": [_target("COM9", 2, uid=BRIDGE_UID)]},
        {"complete": True, "targets": [_target("COM9", 0, complete=False)]},
        {"key": "OTHER"},
        {"targets": [_target("OTHER", 0)]},
        {"peer": "0011223344556678"},
        {"targets": [_target("COM9", 0), _target("COM9", 0)]},
        {"generation": str(2**64)},
        {"generation": GEN},
        {"targets": [_target("COM9", 0, boot_id=str(2**64))]},
        {"targets": [_target("COM9", 0, boot_id=BOOT)]},
        {"targets": [_target("COM9", 0, uid="0" * 32)]},
    ],
)
def test_corrupt_or_forged_observations_fail_closed(monkeypatch, override):
    monkeypatch.setattr(
        o._native, "inspect_radio_json", lambda *_: _payload(**override)
    )
    with pytest.raises(ValueError):
        o.Board.inspect_radio("COM9", transport="esb", peer=PEER)


def test_feature_status_supported_but_unavailable_and_supports_semantics(monkeypatch):
    features = [
        {
            "id": 18,
            "supported": True,
            "available": False,
            "enabled": False,
            "reason": 4,
            "parameters": [1, 1, 1, 0],
        },
        {
            "id": 19,
            "supported": True,
            "available": None,
            "enabled": None,
            "reason": 0,
        },
        {"id": 20, "supported": True},
        {"id": 21, "supported": False},
    ]
    targets = [
        _target("COM9", 0, link=3, uid=BOARD_UID, features=features),
        _target("COM9", 2, link=3, uid=BRIDGE_UID),
        _target("COM9", 3, link=3, uid=RECEIVER_UID),
    ]
    monkeypatch.setattr(
        o._native,
        "inspect_radio_json",
        lambda *_: _payload(transport="esb", key="COM9", peer=PEER, targets=targets),
    )
    result = o.Board.inspect_radio(
        "COM9", transport="esb", peer=PEER, features=[18, 19, 20, 21]
    )
    by_id = {item.id: item for item in result.board.features}
    assert result.supports(18) is True
    assert (by_id[18].available, by_id[18].enabled, by_id[18].reason) == (
        False,
        False,
        4,
    )
    assert by_id[18].parameters == bytes((1, 1, 1, 0))
    assert result.supports(19) is True
    assert (by_id[19].available, by_id[19].enabled, by_id[19].reason) == (
        None,
        None,
        0,
    )
    assert result.supports(20) is True
    assert (by_id[20].available, by_id[20].enabled, by_id[20].reason) == (
        None,
        None,
        None,
    )
    assert result.supports(21) is False
    assert (by_id[21].available, by_id[21].enabled, by_id[21].reason) == (
        None,
        None,
        None,
    )
    assert pickle.loads(pickle.dumps(result)) == result


@pytest.mark.parametrize(
    "raw_rates, expected",
    [
        (_OMIT, None),
        (None, None),
        ([], ()),
        ([250, 500], (250, 500)),
    ],
)
def test_effective_rates_distinguishes_none_empty_and_values(
    monkeypatch, raw_rates, expected
):
    targets = [
        _target("COM9", 0, link=3, uid=BOARD_UID, effective_rates=raw_rates),
        _target("COM9", 2, link=3, uid=BRIDGE_UID),
        _target("COM9", 3, link=3, uid=RECEIVER_UID),
    ]
    monkeypatch.setattr(
        o._native,
        "inspect_radio_json",
        lambda *_: _payload(transport="esb", key="COM9", peer=PEER, targets=targets),
    )
    result = o.Board.inspect_radio("COM9", transport="esb", peer=PEER, features=[2])
    if expected is None:
        assert result.board.effective_rates is None
    else:
        assert result.board.effective_rates == expected
        assert result.board.effective_rates is not None
    assert result.targets[1].effective_rates is None
    assert result.targets[2].effective_rates is None
    assert pickle.loads(pickle.dumps(result)) == result


def test_usb_and_radio_do_not_share_status_or_rates(monkeypatch):
    usb_feature = {
        "id": 2,
        "supported": True,
        "schema": 1,
        "parameters": [3, 250, 0, 250, 0, 244, 1, 232, 3],
        "available": True,
        "enabled": True,
        "reason": 0,
    }
    ble_feature = {
        "id": 2,
        "supported": True,
        "schema": 1,
        "parameters": [2, 250, 0, 250, 0, 244, 1],
        "available": False,
        "enabled": False,
        "reason": 4,
    }
    esb_feature = {
        "id": 2,
        "supported": True,
        "schema": 1,
        "parameters": [1, 250, 0, 250, 0],
        "available": True,
        "enabled": False,
        "reason": 6,
    }

    def radio_snapshot(t, k, p, f, timeout):
        if t == "ble":
            targets = [
                _target(
                    k,
                    0,
                    link=2,
                    uid=BOARD_UID,
                    features=[ble_feature],
                    effective_rates=[250],
                ),
                _target(k, 2, link=2, uid=BRIDGE_UID, effective_rates=None),
            ]
        else:
            targets = [
                _target(
                    k,
                    0,
                    link=3,
                    uid=BOARD_UID,
                    features=[esb_feature],
                    effective_rates=[],
                ),
                _target(k, 2, link=3, uid=BRIDGE_UID),
                _target(k, 3, link=3, uid=RECEIVER_UID, effective_rates=None),
            ]
        return _payload(transport=t, key=k, peer=PEER, targets=targets)

    monkeypatch.setattr(o._native, "inspect_radio_json", radio_snapshot)
    monkeypatch.setattr(
        o._native,
        "inspect_usb_json",
        lambda *_: json.dumps(
            _target(
                "COM4",
                link=1,
                features=[usb_feature],
                effective_rates=[250, 500, 1000],
            )
        ),
    )

    usb = o.Board.inspect_usb(
        "COM4",
        device_type="eeg32",
        controlled_start=True,
        ad1_whitelisted=True,
        features=[2],
    )
    ble = o.Board.inspect_radio("ble:e73", transport="ble", features=[2])
    esb = o.Board.inspect_radio("COM9", transport="esb", peer=PEER, features=[2])

    assert usb.board_uid == ble.board_uid == esb.board_uid == BOARD_UID
    assert usb.effective_rates == (250, 500, 1000)
    assert ble.board.effective_rates == (250,)
    assert esb.board.effective_rates == ()
    assert (
        usb.features[0].available,
        usb.features[0].enabled,
        usb.features[0].reason,
    ) == (
        True,
        True,
        0,
    )
    assert (
        ble.board.features[0].available,
        ble.board.features[0].enabled,
        ble.board.features[0].reason,
    ) == (False, False, 4)
    assert (
        esb.board.features[0].available,
        esb.board.features[0].enabled,
        esb.board.features[0].reason,
    ) == (True, False, 6)
    assert usb.features[0].parameters != ble.board.features[0].parameters
    assert ble.board.features[0].parameters != esb.board.features[0].parameters
    assert all(
        hop.effective_rates is None and hop.features == () for hop in ble.targets[1:]
    )
    assert all(
        hop.effective_rates is None and hop.features == () for hop in esb.targets[1:]
    )


def test_target_does_not_mutate_input_and_supports_legacy_dict():
    raw_legacy = _target(
        "COM4",
        link=1,
        features=[{"id": 18, "supported": True, "parameters": [1, 2, 3]}],
    )
    before_legacy = copy.deepcopy(raw_legacy)
    parsed_legacy = parse_target(raw_legacy, o.TargetInspection)
    assert raw_legacy == before_legacy
    assert isinstance(raw_legacy["features"][0]["parameters"], list)
    assert parsed_legacy.features[0].parameters == bytes((1, 2, 3))
    assert parsed_legacy.features[0].available is None
    assert parsed_legacy.features[0].enabled is None
    assert parsed_legacy.features[0].reason is None
    assert parsed_legacy.effective_rates is None

    raw_rates = _target("COM4", link=1, effective_rates=[250, 500])
    before_rates = copy.deepcopy(raw_rates)
    parsed_rates = parse_target(raw_rates, o.TargetInspection)
    assert raw_rates == before_rates
    assert isinstance(raw_rates["effective_rates"], list)
    assert parsed_rates.effective_rates == (250, 500)


@pytest.mark.parametrize(
    "board_kwargs",
    [
        {"features": ["not-a-dict"]},
        {"features": [{"id": 18}]},
        {"features": [{"id": 18, "supported": 1}]},
        {"features": [{"id": 18, "supported": 0}]},
        {"features": [{"id": 18, "supported": "true"}]},
        {"features": [{"id": 18, "supported": True, "available": 1}]},
        {"features": [{"id": 18, "supported": True, "available": 0}]},
        {"features": [{"id": 18, "supported": True, "available": "false"}]},
        {"features": [{"id": 18, "supported": True, "available": 255}]},
        {"features": [{"id": 18, "supported": True, "enabled": 1}]},
        {"features": [{"id": 18, "supported": True, "enabled": 0}]},
        {"features": [{"id": 18, "supported": True, "enabled": "true"}]},
        {"features": [{"id": 18, "supported": True, "enabled": []}]},
        {"features": [{"id": 18, "supported": True, "reason": -1}]},
        {"features": [{"id": 18, "supported": True, "reason": 256}]},
        {"features": [{"id": 18, "supported": True, "reason": True}]},
        {"features": [{"id": 18, "supported": True, "reason": False}]},
        {"features": [{"id": 18, "supported": True, "reason": 1.0}]},
        {"features": [{"id": 18, "supported": True, "reason": "4"}]},
        {"effective_rates": "250"},
        {"effective_rates": 250},
        {"effective_rates": {}},
        {"effective_rates": [0]},
        {"effective_rates": [-250]},
        {"effective_rates": [65536]},
        {"effective_rates": [True]},
        {"effective_rates": [False]},
        {"effective_rates": [250.0]},
        {"effective_rates": ["250"]},
        {"effective_rates": [None]},
        {"effective_rates": [250, 250]},
        {"effective_rates": [500, 250]},
    ],
)
def test_reject_malformed_status_and_effective_rates(monkeypatch, board_kwargs):
    targets = [
        _target("COM9", 0, link=3, uid=BOARD_UID, **board_kwargs),
        _target("COM9", 2, link=3, uid=BRIDGE_UID),
        _target("COM9", 3, link=3, uid=RECEIVER_UID),
    ]
    monkeypatch.setattr(
        o._native,
        "inspect_radio_json",
        lambda *_: _payload(transport="esb", key="COM9", peer=PEER, targets=targets),
    )
    with pytest.raises(ValueError):
        o.Board.inspect_radio("COM9", transport="esb", peer=PEER)

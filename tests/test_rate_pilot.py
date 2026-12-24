"""No live endpoints. Exercise Board.set_usb_rate_pilot validation and parsing."""

import json
import pickle
from dataclasses import FrozenInstanceError

import omnibci as o
import pytest
from omnibci.rate_pilot import UsbRateReport

UID_LOWER = "000102030405060708090a0b0c0d0e0f"
UID_UPPER = UID_LOWER.upper()
MAX_U32 = (1 << 32) - 1
MAX_U64 = (1 << 64) - 1


def _state_payload(state="verified", **overrides):
    data = {
        "port": "COM3",
        "uid": UID_LOWER,
        "requested_sps": 500,
        "state": state,
        "baseline_sps": 250,
        "baseline_revision": 4,
        "applied_sps": None,
        "applied_revision": None,
        "pending_txid": None,
        "closed": True,
        "error": None,
        "close_error": None,
    }
    if state == "verified":
        data.update(applied_sps=500, applied_revision=5)
    elif state == "not_sent":
        data.update(baseline_sps=None, baseline_revision=None, error="port busy")
    elif state == "rejected":
        data.update(baseline_sps=1000, baseline_revision=9, error="baseline mismatch")
    elif state == "unknown":
        data.update(pending_txid="1", closed=None, error="ack timeout")
    data.update(overrides)
    return data


def _stub_native(monkeypatch, response):
    calls = []

    def fake_native(*args):
        calls.append(args)
        return response() if callable(response) else response

    monkeypatch.setattr(
        o._native, "set_usb_rate_pilot_json", fake_native, raising=False
    )
    return calls


def _call_pilot(**overrides):
    options = {
        "port": "COM3",
        "expected_uid": UID_UPPER,
        "expected_sps": 250,
        "new_sps": 500,
        "controlled_start": True,
        "qualified_pilot": True,
        **overrides,
    }
    return o.Board.set_usb_rate_pilot(**options)


def test_api_is_staticmethod_and_exported():
    assert isinstance(o.Board.__dict__["set_usb_rate_pilot"], staticmethod)
    assert "UsbRateReport" in o.__all__
    assert o.UsbRateReport is UsbRateReport


def test_verified_report_preserves_leading_zero_uid_and_calls_once(monkeypatch):
    calls = _stub_native(monkeypatch, lambda: json.dumps(_state_payload("verified")))
    report = _call_pilot(expected_uid=UID_LOWER)
    assert calls == [("COM3", UID_UPPER, 250, 500, True, True)]
    assert report == UsbRateReport(
        port="COM3",
        uid=UID_UPPER,
        requested_sps=500,
        state="verified",
        baseline_sps=250,
        baseline_revision=4,
        applied_sps=500,
        applied_revision=5,
        pending_txid=None,
        closed=True,
        error=None,
        close_error=None,
    )
    assert pickle.loads(pickle.dumps(report)) == report
    with pytest.raises(FrozenInstanceError):
        report.state = "rejected"  # type: ignore[misc]


@pytest.mark.parametrize(
    "baseline_revision, applied_revision, closed, close_error",
    [
        (1, 2, False, "close failed"),
        (MAX_U32 - 1, MAX_U32, True, None),
    ],
)
def test_verified_revision_bounds_and_independent_close_error(
    monkeypatch, baseline_revision, applied_revision, closed, close_error
):
    _stub_native(
        monkeypatch,
        lambda: json.dumps(
            _state_payload(
                "verified",
                baseline_revision=baseline_revision,
                applied_revision=applied_revision,
                closed=closed,
                error=None,
                close_error=close_error,
            )
        ),
    )
    report = _call_pilot()
    assert report.state == "verified"
    assert report.baseline_revision == baseline_revision
    assert report.applied_revision == applied_revision
    assert report.closed is closed
    assert report.error is None
    assert report.close_error == close_error


@pytest.mark.parametrize(
    "txid_str, expected_txid",
    [
        ("1", 1),
        (str(2**53 + 1), 2**53 + 1),
        (str(MAX_U64), MAX_U64),
    ],
)
def test_unknown_preserves_nonzero_u64_txid_and_never_retries(
    monkeypatch, txid_str, expected_txid
):
    calls = _stub_native(
        monkeypatch,
        lambda: json.dumps(_state_payload("unknown", pending_txid=txid_str)),
    )
    report = _call_pilot()
    assert len(calls) == 1
    assert report.state == "unknown"
    assert report.pending_txid == expected_txid
    assert type(report.pending_txid) is int
    assert report.applied_sps is None
    assert report.applied_revision is None
    assert report.closed is None
    assert report.error == "ack timeout"
    assert report.close_error is None


@pytest.mark.parametrize(
    "state, overrides",
    [
        ("not_sent", {}),
        ("not_sent", {"closed": False, "close_error": "drop failed"}),
        ("not_sent", {"baseline_sps": 1, "baseline_revision": 1}),
        ("rejected", {}),
        ("rejected", {"baseline_sps": None, "baseline_revision": None}),
        ("rejected", {"baseline_sps": 65535, "baseline_revision": MAX_U32}),
        ("rejected", {"closed": False, "close_error": "drop failed"}),
        ("unknown", {"baseline_sps": None, "baseline_revision": None}),
    ],
)
def test_non_verified_valid_reports(monkeypatch, state, overrides):
    payload = _state_payload(state, **overrides)
    _stub_native(monkeypatch, lambda: json.dumps(payload))
    report = _call_pilot()
    assert report.state == state
    assert report.baseline_sps == payload["baseline_sps"]
    assert report.baseline_revision == payload["baseline_revision"]
    assert report.applied_sps is None
    assert report.applied_revision is None
    assert report.closed is payload["closed"]
    assert report.error == payload["error"]
    assert report.close_error == payload["close_error"]


def test_missing_native_entrypoint_raises_invalid_state(monkeypatch):
    monkeypatch.delattr(o._native, "set_usb_rate_pilot_json", raising=False)
    with pytest.raises(o.InvalidStateError):
        _call_pilot()


@pytest.mark.parametrize(
    "overrides",
    [
        {"controlled_start": False, "qualified_pilot": False},
        {"qualified_pilot": False},
        {"controlled_start": False},
    ],
)
def test_omitted_declarations_fail_before_checking_native_entrypoint(
    monkeypatch, overrides
):
    monkeypatch.delattr(o._native, "set_usb_rate_pilot_json", raising=False)
    options = {
        "port": "COM3",
        "expected_uid": UID_UPPER,
        "expected_sps": 250,
        "new_sps": 500,
    }
    if overrides.get("controlled_start") is not False:
        options["controlled_start"] = True
    if overrides.get("qualified_pilot") is not False:
        options["qualified_pilot"] = True
    with pytest.raises(ValueError):
        o.Board.set_usb_rate_pilot(**options)


@pytest.mark.parametrize(
    "kwargs",
    [
        {"controlled_start": False},
        {"controlled_start": 1},
        {"controlled_start": "true"},
        {"controlled_start": None},
        {"qualified_pilot": False},
        {"qualified_pilot": 1},
        {"qualified_pilot": "true"},
        {"qualified_pilot": None},
        {"port": ""},
        {"port": "   "},
        {"port": " COM3"},
        {"port": "COM3 "},
        {"port": "\tCOM3"},
        {"port": "COM3\n"},
        {"port": "COM\x003"},
        {"port": 123},
        {"expected_uid": ""},
        {"expected_uid": "0" * 32},
        {"expected_uid": "f" * 32},
        {"expected_uid": "F" * 32},
        {"expected_uid": "0" * 31},
        {"expected_uid": "0" * 33},
        {"expected_uid": "g" * 32},
        {"expected_uid": UID_LOWER[:-1] + "\n"},
        {"expected_uid": 123},
        {"expected_sps": True},
        {"expected_sps": False},
        {"expected_sps": 125},
        {"expected_sps": 2000},
        {"expected_sps": 250.0},
        {"expected_sps": "250"},
        {"new_sps": True},
        {"new_sps": 250},
        {"new_sps": 1000.0},
        {"expected_sps": 500, "new_sps": 500},
        {"expected_sps": 1000, "new_sps": 1000},
    ],
)
def test_invalid_inputs_rejected_before_native(monkeypatch, kwargs):
    def fail(*_args):
        pytest.fail("native entrypoint must not be called")

    monkeypatch.setattr(o._native, "set_usb_rate_pilot_json", fail, raising=False)
    with pytest.raises(ValueError):
        _call_pilot(**kwargs)


@pytest.mark.parametrize(
    "raw_factory",
    [
        lambda: {},
        lambda: "not json",
        lambda: "[]",
        lambda: "NaN",
        lambda: json.dumps(
            {k: v for k, v in _state_payload().items() if k != "close_error"}
        ),
        lambda: json.dumps({**_state_payload(), "extra": 1}),
        lambda: (
            '{"port":"COM3","port":"COM3","uid":"'
            + UID_UPPER
            + '","requested_sps":500,"state":"not_sent","baseline_sps":null,"baseline_revision":null,"applied_sps":null,"applied_revision":null,"pending_txid":null,"closed":true,"error":"port busy","close_error":null}'
        ),
        lambda: json.dumps(_state_payload(port="COM9")),
        lambda: json.dumps(_state_payload(uid="0" * 32)),
        lambda: json.dumps(_state_payload(uid="000102030405060708090A0B0C0D0E0E")),
        lambda: json.dumps(_state_payload(requested_sps=1000)),
        lambda: json.dumps(_state_payload(requested_sps=True)),
        lambda: json.dumps(_state_payload(state="pending")),
        # Applied values forbidden on non-verified states.
        lambda: json.dumps(_state_payload("not_sent", applied_sps=500)),
        lambda: json.dumps(_state_payload("rejected", applied_revision=5)),
        lambda: json.dumps(
            _state_payload("unknown", applied_sps=500, applied_revision=5)
        ),
        # Baseline sps/revision must be present or absent together.
        lambda: json.dumps(
            _state_payload("not_sent", baseline_sps=250, baseline_revision=None)
        ),
        lambda: json.dumps(
            _state_payload("not_sent", baseline_sps=None, baseline_revision=4)
        ),
        lambda: json.dumps(
            _state_payload("rejected", baseline_sps=None, baseline_revision=9)
        ),
        lambda: json.dumps(
            _state_payload("unknown", baseline_sps=250, baseline_revision=None)
        ),
        # Numeric bounds and strict int vs bool/float.
        lambda: json.dumps(_state_payload("verified", baseline_sps=None)),
        lambda: json.dumps(
            _state_payload("verified", baseline_sps=None, baseline_revision=None)
        ),
        lambda: json.dumps(_state_payload("verified", baseline_sps=1000)),
        lambda: json.dumps(_state_payload("verified", baseline_sps=True)),
        lambda: json.dumps(_state_payload("verified", baseline_sps=False)),
        lambda: json.dumps(_state_payload("rejected", baseline_sps=0)),
        lambda: json.dumps(_state_payload("rejected", baseline_sps=65536)),
        lambda: json.dumps(_state_payload("verified", baseline_revision=None)),
        lambda: json.dumps(
            _state_payload("verified", baseline_revision=0, applied_revision=1)
        ),
        lambda: json.dumps(_state_payload("verified", baseline_revision=-1)),
        lambda: json.dumps(_state_payload("verified", baseline_revision=True)),
        lambda: json.dumps(_state_payload("rejected", baseline_revision=0)),
        lambda: json.dumps(_state_payload("rejected", baseline_revision=MAX_U32 + 1)),
        lambda: json.dumps(
            _state_payload(
                "verified", baseline_revision=MAX_U32, applied_revision=MAX_U32 + 1
            )
        ),
        lambda: json.dumps(_state_payload("verified", applied_sps=None)),
        lambda: json.dumps(_state_payload("verified", applied_sps=1000)),
        lambda: json.dumps(_state_payload("verified", applied_sps=0)),
        lambda: json.dumps(_state_payload("verified", applied_sps=65536)),
        lambda: json.dumps(_state_payload("verified", applied_sps=True)),
        lambda: json.dumps(_state_payload("verified", applied_revision=None)),
        lambda: json.dumps(_state_payload("verified", applied_revision=0)),
        lambda: json.dumps(_state_payload("verified", applied_revision=4)),
        lambda: json.dumps(_state_payload("verified", applied_revision=6)),
        lambda: json.dumps(_state_payload("verified", applied_revision=True)),
        # pending_txid: canonical non-zero u64 decimal string, only on unknown.
        lambda: json.dumps(_state_payload("unknown", pending_txid=None)),
        lambda: json.dumps(_state_payload("unknown", pending_txid="0")),
        lambda: json.dumps(_state_payload("unknown", pending_txid=str(MAX_U64 + 1))),
        lambda: json.dumps(_state_payload("unknown", pending_txid=str(2**80))),
        lambda: json.dumps(_state_payload("unknown", pending_txid=str(2**80 + 7))),
        lambda: json.dumps(_state_payload("unknown", pending_txid=2**53 + 1)),
        lambda: json.dumps(_state_payload("unknown", pending_txid="")),
        lambda: json.dumps(_state_payload("unknown", pending_txid="-1")),
        lambda: json.dumps(_state_payload("unknown", pending_txid="+1")),
        lambda: json.dumps(_state_payload("unknown", pending_txid="01")),
        lambda: json.dumps(_state_payload("unknown", pending_txid="12a")),
        lambda: json.dumps(_state_payload("unknown", pending_txid=" 1")),
        lambda: json.dumps(_state_payload("unknown", pending_txid="1\n")),
        lambda: json.dumps(_state_payload("unknown", pending_txid=True)),
        lambda: json.dumps(_state_payload("verified", pending_txid="1")),
        lambda: json.dumps(_state_payload("not_sent", pending_txid="1")),
        lambda: json.dumps(_state_payload("rejected", pending_txid="1")),
        # closed / close_error invariants and strict bool vs int.
        lambda: json.dumps(_state_payload("verified", closed=1)),
        lambda: json.dumps(_state_payload("verified", closed=0)),
        lambda: json.dumps(_state_payload("verified", closed=None)),
        lambda: json.dumps(_state_payload("not_sent", closed=None)),
        lambda: json.dumps(_state_payload("rejected", closed=None)),
        lambda: json.dumps(_state_payload("unknown", closed=True)),
        lambda: json.dumps(
            _state_payload("unknown", closed=False, close_error="drop failed")
        ),
        lambda: json.dumps(
            _state_payload("unknown", closed=None, close_error="drop failed")
        ),
        lambda: json.dumps(
            _state_payload("verified", closed=True, close_error="stale")
        ),
        lambda: json.dumps(_state_payload("verified", closed=False, close_error=None)),
        lambda: json.dumps(_state_payload("verified", closed=False, close_error="")),
        lambda: json.dumps(_state_payload("verified", closed=False, close_error="   ")),
        lambda: json.dumps(_state_payload("not_sent", closed=False, close_error=None)),
        lambda: json.dumps(
            _state_payload("rejected", closed=True, close_error="unexpected")
        ),
        lambda: json.dumps(_state_payload("verified", closed=False, close_error=123)),
        # error invariants.
        lambda: json.dumps(_state_payload("verified", error="unexpected")),
        lambda: json.dumps(_state_payload("verified", error="")),
        lambda: json.dumps(_state_payload("verified", error=123)),
        lambda: json.dumps(_state_payload("not_sent", error=None)),
        lambda: json.dumps(_state_payload("not_sent", error="")),
        lambda: json.dumps(_state_payload("not_sent", error="   ")),
        lambda: json.dumps(_state_payload("rejected", error=None)),
        lambda: json.dumps(_state_payload("unknown", error=None)),
        lambda: json.dumps(_state_payload("unknown", error="   ")),
        lambda: json.dumps(_state_payload("unknown", error=123)),
    ],
)
def test_corrupt_native_response_fails_closed_without_retry(monkeypatch, raw_factory):
    calls = _stub_native(monkeypatch, raw_factory)
    with pytest.raises(ValueError):
        _call_pilot()
    assert len(calls) == 1

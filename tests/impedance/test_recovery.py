from dataclasses import replace

import omnibci as o
import pytest

from ..helpers.devices import configure_calls, control_calls
from ..helpers.esp32 import lead_off_calls
from ..helpers.signals import carrier, split_batches


def assert_restored(rig, fake, board):
    assert board.get_config() == replace(rig.DEFAULT_CONFIG, verified=True)
    if rig.DEVICE_TYPE == "esp32":
        assert lead_off_calls(fake)[-1] == 0
        assert fake.lead_off == 0
    else:
        assert configure_calls(fake)[-1]["loff_mask"] == 0


def test_configure_failure_still_restores_loff_off_without_hiding_primary(rig):
    fake = rig.FakeDevice(
        state="ready",
        configure_failures=[o.ConfigurationError("measurement rejected")],
    )
    board = o.Board(fake, rig.DEVICE_TYPE)
    with pytest.raises(o.ConfigurationError, match="measurement rejected") as error:
        board.measure_impedance(timeout=1.0)
    assert not getattr(error.value, "__notes__", [])
    if rig.DEVICE_TYPE == "esp32":
        assert lead_off_calls(fake) == [0]
    assert_restored(rig, fake, board)
    assert fake.state == "ready"


def test_start_failure_restores_loff_off(rig):
    values = rig.all_channels(carrier())
    fake = rig.FakeDevice(
        state="ready",
        batches=split_batches(values),
        start_failures=[o.DeviceTimeoutError("start timeout")],
    )
    board = o.Board(fake, rig.DEVICE_TYPE)
    with pytest.raises(o.DeviceTimeoutError, match="start timeout"):
        board.measure_impedance(timeout=1.0)
    assert_restored(rig, fake, board)
    assert "start" in control_calls(fake)


def test_read_failure_stops_and_restores(rig):
    values = rig.all_channels(carrier())
    fake = rig.FakeDevice(
        state="ready",
        batches=split_batches(values),
        read_error=o.DeviceTimeoutError("read timeout"),
    )
    board = o.Board(fake, rig.DEVICE_TYPE)
    with pytest.raises(o.DeviceTimeoutError, match="timed out"):
        board.measure_impedance(timeout=1.0)
    assert control_calls(fake).count("stop") == 2
    assert_restored(rig, fake, board)
    assert fake.state == "ready"


def test_measurement_stop_failure_reports_unconfirmed_loff(rig):
    values = rig.all_channels(carrier())
    fake = rig.FakeDevice(
        state="ready",
        batches=split_batches(values),
        stop_failures=[None, o.TransportError("stop failed")],
    )
    board = o.Board(fake, rig.DEVICE_TYPE)
    with pytest.raises(o.TransportError, match="stop failed") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "may remain enabled" in note
    assert fake.state == "faulted"
    assert board._closed


def test_keyboard_interrupt_still_stops_and_restores(rig):
    fake = rig.FakeDevice(
        state="ready",
        read_error=KeyboardInterrupt("interrupted"),
    )
    board = o.Board(fake, rig.DEVICE_TYPE)
    with pytest.raises(KeyboardInterrupt, match="interrupted"):
        board.measure_impedance(timeout=1.0)
    assert control_calls(fake).count("stop") == 2
    assert_restored(rig, fake, board)
    assert fake.state == "ready"


def test_stop_not_confirmed_after_read_is_reported(rig):
    values = rig.all_channels(carrier())
    fake = rig.FakeDevice(state="ready", batches=split_batches(values))
    stops = 0

    def stop_without_ready(timeout):
        nonlocal stops
        stops += 1
        fake.calls.append(("stop", None))
        fake.state = "streaming" if stops >= 2 else "ready"

    fake.stop = stop_without_ready
    board = o.Board(fake, rig.DEVICE_TYPE)
    with pytest.raises(o.InvalidStateError, match="not confirmed") as error:
        board.measure_impedance(timeout=1.0)
    note = " ".join(error.value.__notes__)
    assert "LOFF" in note
    assert "may remain enabled" in note
    assert board._closed


def test_measurement_owns_board_until_restoration_finishes(rig):
    import threading

    entered = threading.Event()
    release = threading.Event()
    observed = threading.Event()
    fake = rig.FakeDevice(
        state="ready", batches=split_batches(rig.all_channels(carrier()))
    )
    original_read = fake.read

    def blocking_read(timeout):
        entered.set()
        assert release.wait(2)
        return original_read(timeout)

    fake.read = blocking_read
    board = o.Board(fake, rig.DEVICE_TYPE)
    errors = []

    def measure():
        try:
            board.measure_impedance()
        except BaseException as error:
            errors.append(error)

    def inspect():
        assert_restored(rig, fake, board)
        observed.set()

    measurement = threading.Thread(target=measure)
    observation = threading.Thread(target=inspect)
    measurement.start()
    try:
        assert entered.wait(2)
        observation.start()
        assert not observed.wait(0.05)
    finally:
        release.set()
        measurement.join(2)
        observation.join(2)
    assert not measurement.is_alive()
    assert not observation.is_alive()
    assert not errors
    assert observed.is_set()


def test_unconfirmed_restoration_isolates_failed_session(rig):
    fake = rig.FakeDevice(
        state="ready",
        batches=split_batches(rig.all_channels(carrier())),
        configure_failures=[
            None,
            o.ConfigurationError("restore failed"),
            o.ConfigurationError("restore failed"),
        ],
    )
    board = o.Board(fake, rig.DEVICE_TYPE)
    with pytest.raises(o.ConfigurationError):
        board.measure_impedance()
    # GUI closes a failed transaction rather than allowing EEG with uncertain LOFF.
    with pytest.raises(o.DisconnectedError):
        board.start()
    assert any(name == "close" for name, _ in fake.calls)


def test_failed_close_does_not_replace_measurement_error_or_reopen_session(rig):
    primary = o.ConfigurationError("measurement rejected")
    fake = rig.FakeDevice(
        state="ready",
        configure_failures=[primary, o.ConfigurationError("restore rejected")],
    )

    def fail_close(timeout):
        raise o.DisconnectedError("link lost")

    fake.close = fail_close
    board = o.Board(fake, rig.DEVICE_TYPE)
    with pytest.raises(o.ConfigurationError) as caught:
        board.measure_impedance()
    assert caught.value is primary
    notes = " ".join(primary.__notes__)
    assert "link lost" in notes
    assert "restore rejected" in notes
    with pytest.raises(o.DisconnectedError, match="closed"):
        board.start()

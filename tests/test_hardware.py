"""Opt in to real acquisition or a separate ESB impedance test."""

import os
import time

import pytest
from omnibci import Board, Stm32Config, TriggerController


@pytest.mark.hardware
@pytest.mark.skipif(
    not os.environ.get("OMNIBCI_TEST_ENDPOINT"), reason="real board not requested"
)
def test_real_board_acquisition():
    device_type = os.environ.get("OMNIBCI_TEST_DEVICE_TYPE", "eeg8")
    with Board.connect(
        os.environ["OMNIBCI_TEST_ENDPOINT"], device_type=device_type, timeout=20
    ) as board:
        assert board.get_config().verified
        board.start()
        batch = board.read(250, timeout=10)
        assert batch.eeg_uv.shape == (
            250,
            32 if device_type in ("stm32", "eeg32") else 8,
        )
        board.stop()


@pytest.mark.hardware
@pytest.mark.skipif(
    not (
        os.environ.get("OMNIBCI_TEST_ENDPOINT")
        and os.environ.get("OMNIBCI_TEST_DEVICE_TYPE") in ("eeg32", "stm32")
        and os.environ.get("OMNIBCI_TEST_TRIGGER_PORT")
    ),
    reason="EEG-32 and a separate wired trigger port must be explicitly selected",
)
def test_eeg32_and_standalone_trigger():
    """Send one marker on the explicitly selected trigger fixture."""
    with (
        Board.connect(
            os.environ["OMNIBCI_TEST_ENDPOINT"], device_type="eeg32", timeout=25
        ) as board,
        TriggerController(os.environ["OMNIBCI_TEST_TRIGGER_PORT"]) as trigger,
    ):
        board.start()
        try:
            board.read(125, timeout=3)
            board.read_triggers()
            trigger.send(7)
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                board.read(timeout=1)
                if any(event.code == 7 for event in board.read_triggers()):
                    return
            pytest.fail("EEG-32 did not report the trigger marker")
        finally:
            board.stop()


@pytest.mark.hardware
@pytest.mark.skipif(
    not os.environ.get("OMNIBCI_TEST_ESB_IMPEDANCE_ENDPOINT"),
    reason="ESB impedance measurement not requested",
)
def test_esb_impedance_immediately_after_reconnect():
    endpoint = os.environ["OMNIBCI_TEST_ESB_IMPEDANCE_ENDPOINT"]
    assert endpoint.startswith("esb://")
    with Board.connect(endpoint, device_type="eeg32", timeout=20) as board:
        board.start()
        board.read(250, timeout=10)
        board.stop()
        assert board.snapshot.samples >= 250

    # The idle STOP before LOFF can return the previous connection's totals.
    with Board.connect(endpoint, device_type="eeg32", timeout=20) as board:
        result = board.measure_impedance()
        assert len(result.values_kohm) == 32
        snapshot = board.snapshot
        assert snapshot.state == "ready"
        assert snapshot.generation == 1
        assert snapshot.samples >= 1000
        assert snapshot.missing_samples == snapshot.crc_errors == 0
        assert isinstance(snapshot.config, Stm32Config)
        assert snapshot.config.verified and snapshot.config.loff_mask == 0
        assert snapshot.config.bias_mask == snapshot.config.enabled_mask

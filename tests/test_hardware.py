"""Opt in to real acquisition or a separate ESB impedance test."""

import os

import pytest
from omnibci import Board, Stm32Config


@pytest.mark.hardware
@pytest.mark.skipif(
    not os.environ.get("OMNIBCI_TEST_ENDPOINT"), reason="real board not requested"
)
def test_real_board_acquisition():
    device_type = os.environ.get("OMNIBCI_TEST_DEVICE_TYPE", "esp32")
    with Board.connect(
        os.environ["OMNIBCI_TEST_ENDPOINT"], device_type=device_type, timeout=20
    ) as board:
        assert board.get_config().verified
        board.start()
        batch = board.read(250, timeout=10)
        assert batch.eeg_uv.shape == (250, 32 if device_type == "stm32" else 8)
        board.stop()


@pytest.mark.hardware
@pytest.mark.skipif(
    not os.environ.get("OMNIBCI_TEST_ESB_IMPEDANCE_ENDPOINT"),
    reason="ESB impedance measurement not requested",
)
def test_esb_impedance_immediately_after_reconnect():
    endpoint = os.environ["OMNIBCI_TEST_ESB_IMPEDANCE_ENDPOINT"]
    assert endpoint.startswith("esb://")
    with Board.connect(endpoint, device_type="stm32", timeout=20) as board:
        board.start()
        board.read(250, timeout=10)
        board.stop()
        assert board.snapshot.samples >= 250

    # The idle STOP before LOFF can return the previous connection's totals.
    with Board.connect(endpoint, device_type="stm32", timeout=20) as board:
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

import os
import select
import sys

import pytest
from omnibci import TriggerController, _native


class Port:
    def __init__(self, baud_rate=10_000):
        self.open = True
        self.sent = []
        self._baud_rate = baud_rate

    def baud_rate(self):
        return self._baud_rate

    def send(self, code):
        if not self.open:
            raise RuntimeError("closed")
        self.sent.append(code)

    def close(self):
        self.open = False

    def is_open(self):
        return self.open


def test_trigger_context_and_codes(monkeypatch):
    port = Port()

    class Factory:
        @staticmethod
        def connect(name, timeout, baud_rate=10_000):
            assert (name, timeout, baud_rate) == ("COM_TEST", 1.0, 10_000)
            return port

    monkeypatch.setattr(_native, "NativeTriggerController", Factory)
    with TriggerController.connect("COM_TEST") as controller:
        assert controller.is_open
        assert controller.baud_rate == 10_000
        for code in (0, 7, 7, 255):
            controller.send(code)
        for bad in (-1, 256, True, 1.5, "7", None):
            with pytest.raises(ValueError):
                controller.send(bad)
    assert port.sent == [0, 7, 7, 255]
    assert not controller.is_open
    controller.close()
    with pytest.raises(RuntimeError):
        controller.send(1)


def test_trigger_custom_baud_rate_and_validation(monkeypatch):
    seen = []

    class Factory:
        @staticmethod
        def connect(name, timeout, baud_rate=10_000):
            seen.append((name, timeout, baud_rate))
            return Port(baud_rate)

    monkeypatch.setattr(_native, "NativeTriggerController", Factory)
    with TriggerController.connect(
        "COM_V1", baud_rate=TriggerController.EEG8_V1_BAUD_RATE
    ) as controller:
        assert controller.baud_rate == 1_200
    assert seen == [("COM_V1", 1.0, 1_200)]

    for bad in (0, -1, True, False, 1200.0, "1200"):
        with pytest.raises(ValueError, match="baud_rate"):
            TriggerController("COM_V1", baud_rate=bad)


def test_trigger_exception_releases_port(monkeypatch):
    port = Port()

    class Factory:
        @staticmethod
        def connect(name, timeout, baud_rate=10_000):
            return port

    monkeypatch.setattr(_native, "NativeTriggerController", Factory)
    with pytest.raises(RuntimeError):
        with TriggerController("COM_TEST"):
            raise RuntimeError("experiment failed")
    assert not port.open


@pytest.mark.parametrize(
    "port,timeout",
    [("", 1), (" ", 1), (None, 1), ("x", 0), ("x", float("nan")), ("x", 61)],
)
def test_trigger_invalid_arguments_do_not_open(port, timeout):
    with pytest.raises(ValueError):
        TriggerController(port, timeout=timeout)


@pytest.mark.skipif(sys.platform != "linux", reason="Linux pseudo-terminal")
def test_native_trigger_frames_and_close():
    master, slave = os.openpty()
    try:
        with TriggerController(os.ttyname(slave)) as controller:
            assert controller.is_open
            for code in (0, 7, 7, 255):
                controller.send(code)
                frame = b""
                while len(frame) < 3:
                    assert select.select([master], [], [], 1)[0]
                    part = os.read(master, 3 - len(frame))
                    assert part
                    frame += part
                assert frame == bytes((0xA5, code, code ^ 0xFF))
        assert not controller.is_open
    finally:
        os.close(slave)
        os.close(master)

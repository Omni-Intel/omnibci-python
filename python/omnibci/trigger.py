"""Serial trigger dispatch using the Rust SDK; no Python serial implementation."""

from __future__ import annotations

from . import _native
from .config import _timeout


class TriggerController:
    """Own a configurable serial 8N1 trigger port (default 10000 baud; 1200 for EEG-8-V1).

    send() confirms host dispatch only. Read the acquisition device's hardware
    trigger events for device timestamps and confirmation of reception.
    """

    DEFAULT_BAUD_RATE: int = 10_000
    EEG8_V1_BAUD_RATE: int = 1_200
    ESP32_8CH_BAUD_RATE: int = 1_200

    def __init__(
        self,
        port: str,
        *,
        timeout: float = 1.0,
        baud_rate: int = DEFAULT_BAUD_RATE,
    ):
        if not isinstance(port, str) or not port.strip():
            raise ValueError("port must be a nonempty string")
        if type(baud_rate) is not int or baud_rate <= 0:
            raise ValueError("baud_rate must be a positive integer")
        self._controller = _native.NativeTriggerController.connect(
            port, _timeout(timeout), baud_rate
        )

    @classmethod
    def connect(
        cls,
        port: str,
        *,
        timeout: float = 1.0,
        baud_rate: int = DEFAULT_BAUD_RATE,
    ) -> TriggerController:
        return cls(port, timeout=timeout, baud_rate=baud_rate)

    @staticmethod
    def available_ports() -> list[str]:
        """Return serial candidates; these are not verified trigger generators."""
        return _native.NativeTriggerController.available_ports()

    @property
    def baud_rate(self) -> int:
        return self._controller.baud_rate()

    @property
    def is_open(self) -> bool:
        return self._controller.is_open()

    def send(self, code: int) -> None:
        if type(code) is not int or not 0 <= code <= 255:
            raise ValueError("code must be an integer in [0, 255]")
        self._controller.send(code)

    def close(self) -> None:
        self._controller.close()

    def __enter__(self) -> TriggerController:
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

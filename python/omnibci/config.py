"""Validated board configurations and conversion to SDK fields."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

_MODES = ("both_bias", "eeg", "no_bias", "shorted", "test")
_IMPEDANCE_MODES = ("both_bias", "eeg", "no_bias")


def _timeout(value: float) -> float:
    if (
        isinstance(value, bool)
        or not isinstance(value, (float, int))
        or not math.isfinite(value)
        or not 0 < value <= 60
    ):
        raise ValueError("timeout must be finite and within (0, 60] seconds")
    return float(value)


def _device_type(value: str) -> str:
    if value not in ("esp32", "stm32"):
        raise ValueError("device_type must be esp32 or stm32")
    return value


@dataclass(frozen=True)
class FrontendConfig:
    reference: Literal["srb1", "srb2"] = "srb1"
    mode: Literal["both_bias", "eeg", "no_bias", "shorted", "test"] = "eeg"
    enabled_mask: int = 255
    bias_mask: int = 255
    srb2_mask: int = 0
    gains: tuple[int, ...] = (24,) * 8
    verified: bool = False
    sample_rate_hz: Literal[250, 500, 1000] = 250

    def __post_init__(self) -> None:
        if type(self.sample_rate_hz) is not int or self.sample_rate_hz not in (
            250,
            500,
            1000,
        ):
            raise ValueError("sample_rate_hz must be 250, 500, or 1000")
        if self.reference not in ("srb1", "srb2") or self.mode not in _MODES:
            raise ValueError("unsupported reference or mode")
        for name in ("enabled_mask", "bias_mask", "srb2_mask"):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= 255:
                raise ValueError(f"{name} must be an integer in [0, 255]")
        gains = tuple(self.gains)
        if len(gains) != 8 or any(
            type(g) is not int or g not in (1, 2, 4, 6, 8, 12, 24) for g in gains
        ):
            raise ValueError("gains must contain 8 values from 1, 2, 4, 6, 8, 12, 24")
        if self.bias_mask & ~self.enabled_mask or self.srb2_mask & ~self.enabled_mask:
            raise ValueError("BIAS and SRB2 channels must be enabled")
        # Firmware retains the SRB2 selection in SRB1 mode; the reference
        # mode controls whether those hardware switches are active.
        object.__setattr__(self, "gains", gains)

    def _wire(self) -> dict:
        return dict(
            sample_rate_hz=self.sample_rate_hz,
            reference=int(self.reference == "srb2"),
            mode=_MODES.index(self.mode),
            enabled_mask=self.enabled_mask,
            bias_mask=self.bias_mask,
            srb2_mask=self.srb2_mask,
            gains=self.gains,
        )

    @classmethod
    def _from_wire(cls, value: dict) -> FrontendConfig:
        return cls(
            sample_rate_hz=value.get("sample_rate_hz", 250),
            reference=("srb1", "srb2")[value["reference"]],
            mode=_MODES[value["mode"]],
            enabled_mask=value["enabled_mask"],
            bias_mask=value["bias_mask"],
            srb2_mask=value["srb2_mask"],
            gains=tuple(value["gains"]),
            verified=value["verified"],
        )


@dataclass(frozen=True)
class Stm32Config:
    """Confirmed full configuration requires AE/BE-capable 32.0.5 firmware."""

    mode: Literal["both_bias", "eeg", "no_bias", "shorted", "test"] = "both_bias"
    enabled_mask: int = 0xFFFFFFFF
    bias_mask: int = 0xFFFFFFFF
    loff_mask: int = 0
    gains: tuple[int, ...] = (24,) * 32
    verified: bool = False
    sample_rate_hz: Literal[250, 500, 1000] = 250

    def __post_init__(self) -> None:
        if self.mode not in _MODES:
            raise ValueError("unsupported mode")
        if type(self.sample_rate_hz) is not int or self.sample_rate_hz not in (
            250,
            500,
            1000,
        ):
            raise ValueError("sample_rate_hz must be 250, 500, or 1000")
        for name in ("enabled_mask", "bias_mask", "loff_mask"):
            value = getattr(self, name)
            if type(value) is not int or not 0 <= value <= 0xFFFFFFFF:
                raise ValueError(f"{name} must be an integer in [0, 4294967295]")
        gains = tuple(self.gains)
        if len(gains) != 32 or any(
            type(g) is not int or g not in (1, 2, 4, 6, 8, 12, 24) for g in gains
        ):
            raise ValueError("gains must contain 32 values from 1, 2, 4, 6, 8, 12, 24")
        if self.bias_mask & ~self.enabled_mask or self.loff_mask & ~self.enabled_mask:
            raise ValueError("BIAS and LOFF channels must be enabled")
        if self.loff_mask and _MODES.index(self.mode) > 2:
            raise ValueError("LOFF requires both_bias, eeg or no_bias mode")
        object.__setattr__(self, "gains", gains)

    def _wire(self) -> dict:
        return dict(
            mode=_MODES.index(self.mode),
            sample_rate_hz=self.sample_rate_hz,
            enabled_mask=self.enabled_mask,
            bias_mask=self.bias_mask,
            loff_mask=self.loff_mask,
            gains=self.gains,
        )

    @classmethod
    def _from_wire(cls, value: dict) -> Stm32Config:
        return cls(
            mode=_MODES[value["mode"]],
            enabled_mask=value["enabled_mask"],
            bias_mask=value["bias_mask"],
            loff_mask=value["loff_mask"],
            gains=tuple(value["gains"]),
            verified=value["verified"],
            sample_rate_hz=value.get("sample_rate_hz", 250),
        )

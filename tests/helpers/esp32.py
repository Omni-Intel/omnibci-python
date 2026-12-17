from collections import deque
from functools import partial

import omnibci as o

from . import signals
from .devices import ImpedanceDevice

DEVICE_TYPE = "esp32"
CHANNELS = 8
all_channels = partial(signals.all_channels, channels=CHANNELS)
fit_window = partial(signals.fit_window, channels=CHANNELS)
DEFAULT_CONFIG = o.FrontendConfig(
    mode="eeg",
    enabled_mask=0xFF,
    bias_mask=0xFF,
    gains=(24,) * 8,
)


class FakeDevice(ImpedanceDevice):
    metadata = dict(firmware="1", hardware="ESP32", protocol="1")

    def __init__(self, *, config=DEFAULT_CONFIG, lead_off_failures=(), **kwargs):
        super().__init__(config=config, **kwargs)
        self.lead_off_failures = deque(lead_off_failures)
        self.lead_off = 0

    def _apply_config(self, parsed):
        if self.lead_off:
            raise o.ConfigurationError("cannot configure with LOFF active")
        super()._apply_config(parsed)

    def set_lead_off(self, mask, timeout):
        self.calls.append(("set_lead_off", mask))
        failure = self._failure(self.lead_off_failures)
        if failure is not None:
            raise failure
        if self.state != "ready":
            raise o.InvalidStateError("lead-off requires a ready board")
        if not mask:
            # SDK set_lead_off(0) clears the isolated impedance queue on success.
            self.batches.clear()
        self.lead_off = mask

    def scan_impedance_esp32(self, mask, series_kohm, timeout):
        self.calls.append(("board_scan", (mask, series_kohm, timeout)))
        return None  # Unverified firmware selects the existing host A9 sequence.


def lead_off_calls(fake):
    return [value for name, value in fake.calls if name == "set_lead_off"]

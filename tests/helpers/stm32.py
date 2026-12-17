from functools import partial

import omnibci as o

from . import signals
from .devices import ImpedanceDevice

DEVICE_TYPE = "stm32"
CHANNELS = 32
all_channels = partial(signals.all_channels, channels=CHANNELS)
fit_window = partial(signals.fit_window, channels=CHANNELS)
DEFAULT_CONFIG = o.Stm32Config(
    mode="eeg",
    enabled_mask=0xFFFFFFFF,
    bias_mask=0xFFFFFFFF,
    gains=(24,) * 32,
)


class FakeDevice(ImpedanceDevice):
    metadata = dict(firmware="1", hardware="STM32", protocol="1", stm32=None, e73=None)

    def __init__(self, *, config=DEFAULT_CONFIG, **kwargs):
        super().__init__(config=config, **kwargs)

import pytest

from ..helpers import esp32, stm32


@pytest.fixture(params=[esp32, stm32], ids=lambda m: m.DEVICE_TYPE)
def rig(request):
    return request.param

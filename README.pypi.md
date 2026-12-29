# OmniBCI Python

Acquire EEG samples from OmniBCI EEG-8 and EEG-32 boards, measure electrode impedance, and decode recorded frames into NumPy arrays. The Python API uses native drivers built with the OmniBCI Rust SDK.

## Installation

Use Python 3.11 or later. The core package installs NumPy 1.26 or later and provides configuration classes, data models, and array utilities. Choose a driver for device discovery, acquisition, or offline decoding.

| Hardware | Install command |
| --- | --- |
| EEG-8 over USB or Bluetooth Low Energy | `python -m pip install "omnibci[eeg8]"` |
| EEG-32 over USB, E73 BLE, or an ESB USB dongle | `python -m pip install "omnibci[eeg32]"` |
| EMG-8 (CH585F wristband) over BLE or an EMG USB dongle | `python -m pip install "omnibci[emg8]"` |
| Standalone serial trigger controller | `python -m pip install "omnibci[trigger]"` |
| EEG-32 with a standalone trigger controller | `python -m pip install "omnibci[eeg32,trigger]"` |
| All drivers | `python -m pip install "omnibci[all]"` |

EEG-32 onboard trigger events only require the EEG-32 driver. You can add drivers later. Each driver requires the same version of the core package.

OmniBCI provides CPython 3.11 ABI3 wheels for Windows, macOS, and Linux on x86-64 and ARM64. Linux wheels require glibc 2.28 or later. Check serial port permissions for USB and Bluetooth permissions for BLE.

## Upgrading from 0.3.6 or 0.3.7

Close any Python processes using the drivers. To keep all device features, run

```sh
python -m pip install --upgrade "omnibci[all]"
python -m pip check
python -c "import omnibci as o; print(o.__version__, o.available_backends())"
```

Restart notebook kernels after upgrading. Discovery now returns `DeviceType.EEG8` or `DeviceType.EEG32`. The legacy inputs `"esp32"` and `"stm32"` still work. String endpoints and offline decoding default to EEG-8, so specify `device_type="eeg32"` for EEG-32.

## Read EEG-32 samples over USB

Install `omnibci[eeg32]` and replace `COM5` with the board's data port. The example reads 250 samples per channel and prints the shape of the array in microvolts.

```python
from omnibci import Board

with Board.connect("serial://COM5", device_type="eeg32", timeout=20) as board:
    board.start()
    try:
        batch = board.read(250, timeout=5)
        print(batch.eeg_uv.shape)  # (250, 32)
    finally:
        board.stop()
```

For an ESB receiver, use `Board.list_dongles()` to list candidates without opening ports. Use `Board.discover_dongles()` to scan with an idle search-mode receiver, then select the board by its full E73 ID.

[Release notes](https://github.com/Omni-Intel/omnibci-python/releases) | [Examples](https://github.com/Omni-Intel/omnibci-python/tree/master/examples) | [Report an issue](https://github.com/Omni-Intel/omnibci-python/issues)

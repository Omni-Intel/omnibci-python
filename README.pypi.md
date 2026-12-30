# OmniBCI Python

Acquire EEG samples from OmniBCI EEG-8 (V0/Legacy, V1, V2; firmware 0.x/2.x and unified 3.x ODDP/ODCP 2.0) and EEG-32 (V1, V1.2; H563 Control V1 & ODDP/ODCP 2.0) boards, measure electrode impedance, handle hardware trigger events, and decode recorded frames into NumPy arrays. The Python API uses native drivers built with the OmniBCI Rust SDK (0.6.1).

## Compatibility

| Hardware | Firmware & Transports | Sample Rates & Trigger Baud |
| --- | --- | --- |
| EEG-8 (V0/Legacy, V1, V2) | Firmware 0.x/2.x & unified 3.x (ODDP/ODCP 2.0) over USB CDC or BLE (V5/V6 with optional hardware events) | 250/500/1000 Hz; V2 USB up to 2000 Hz (fw 3.x), BLE up to 1000 Hz. Trigger: 10000 baud (V2), 1200 baud (V1), none (V0). |
| EEG-32 (V1, V1.2) | H563 Control V1 & ODDP/ODCP 2.0 (32.11.0) over USB CDC, E73 BLE (0.10.0), or ESB Dongle (0.2.1/0.3.x/0.4.0) | 250/500/1000 Hz on USB & ESB; 250 Hz on E73 BLE. Trigger: 10000 baud. |
| Standalone Trigger | External serial trigger controller | `TriggerController(..., baud_rate=10000)` default; `baud_rate=1200` for EEG-8-V1. |

Experimental SDK targets (`bridge64`, `emg-ch585`) and live firmware update are not exposed in `omnibci-python`.

## Installation

Use Python 3.11 or later. The core package installs NumPy 1.26 or later and provides configuration classes, data models, and array utilities. Choose a driver for device discovery, acquisition, or offline decoding.

| Hardware | Install command |
| --- | --- |
| EEG-8 over USB or Bluetooth Low Energy | `python -m pip install "omnibci[eeg8]"` |
| EEG-32 over USB, E73 BLE, or an ESB USB dongle | `python -m pip install "omnibci[eeg32]"` |
| Standalone serial trigger controller | `python -m pip install "omnibci[trigger]"` |
| EEG-32 with a standalone trigger controller | `python -m pip install "omnibci[eeg32,trigger]"` |
| All drivers | `python -m pip install "omnibci[all]"` |

EEG-32 onboard trigger events only require the EEG-32 driver. You can add drivers later. Each driver requires the same version of the core package.

OmniBCI provides CPython 3.11 ABI3 wheels for Windows, macOS, and Linux on x86-64 and ARM64. Linux wheels require glibc 2.28 or later. Check serial port permissions for USB and Bluetooth permissions for BLE.

## Upgrading from 0.3.x or 0.4.0

Close any Python processes using the drivers. To keep all device features, run

```sh
python -m pip install --upgrade "omnibci[all]"
python -m pip check
python -c "import omnibci as o; print(o.__version__, o.SDK_VERSION, o.available_backends())"
```

Restart notebook kernels after upgrading. Discovery returns `DeviceType.EEG8` or `DeviceType.EEG32` (legacy `"esp32"` and `"stm32"` inputs still work). Version 0.5.0 adds `Board.capabilities`, `Board.session_status`, `Board.enable_triggers()`, `Board.read_triggers()` on both EEG-8 and EEG-32, `DeviceInfo.peripheral_uuid`/`display_address`, `FrontendConfig(sample_rate_hz=2000)`, `decode_frames(..., transport="ble")`, `decode_triggers(..., device_type="eeg8", transport="ble")`, `TriggerController(..., baud_rate=1200)`, `ImpedanceScanResult.unmeasured_mask`, and a 12 s default `Board.configure()` timeout for ODCP.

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

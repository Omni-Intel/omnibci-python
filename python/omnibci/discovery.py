"""Enumerate serial ports, BLE peripherals and ESB boards."""

from __future__ import annotations

import json
from typing import Literal

from . import _native
from .config import _device_type, _timeout
from .models import DeviceInfo, DongleBoardInfo, DongleInfo


def discover_dongles(*, timeout: float = 10.0) -> list[DongleInfo]:
    """Probe attached ESB dongles, returning firmware version, mode, and scanned boards."""
    timeout = _timeout(timeout)
    items = json.loads(_native.discover_dongles_json(timeout))
    return [
        DongleInfo(
            port=item["port"],
            mode=item["mode"],
            firmware_version=item.get("firmware_version"),
            boards=tuple(
                DongleBoardInfo(
                    id=board["id"],
                    port=board["port"],
                    rssi_dbm=board.get("rssi_dbm"),
                    owner=board.get("owner"),
                )
                for board in item.get("boards", ())
            ),
        )
        for item in items
    ]


def discover(
    *,
    transport: Literal["serial", "ble", "esb"] = "serial",
    timeout: float = 10.0,
    device_type: Literal["esp32", "stm32"] = "esp32",
) -> list[DeviceInfo]:
    timeout = _timeout(timeout)
    _device_type(device_type)
    if transport == "serial":
        # Enumeration does not open ports; entries are candidates, not verified OmniBCI devices.
        return [
            DeviceInfo(port, port, "serial", port, device_type=device_type)
            for port in _native.serial_ports()
        ]
    if transport == "ble":
        return [
            DeviceInfo(transport="ble", device_type=device_type, **item)
            for item in json.loads(
                _native.discover_ble_json(timeout)
                if device_type == "esp32"
                else _native.discover_ble_json(timeout, device_type)
            )
        ]
    if transport == "esb":
        if device_type != "stm32":
            raise ValueError("transport='esb' requires device_type='stm32'")
        devices: list[DeviceInfo] = []
        for dongle in discover_dongles(timeout=timeout):
            if dongle.mode == "search":
                for board in dongle.boards:
                    devices.append(
                        DeviceInfo(
                            id=f"{board.port}?board={board.id}",
                            name=f"OmniBCI-32CH · {board.id}",
                            transport="esb",
                            address=board.port,
                            rssi_dbm=board.rssi_dbm,
                            device_type="stm32",
                        )
                    )
            else:
                devices.append(
                    DeviceInfo(
                        id=dongle.port,
                        name=f"ESB Dongle ({dongle.port})",
                        transport="esb",
                        address=dongle.port,
                        rssi_dbm=None,
                        device_type="stm32",
                    )
                )
        return devices
    raise ValueError("transport must be serial, ble, or esb")

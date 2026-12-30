"""Enumerate serial ports, BLE peripherals and ESB boards."""

from __future__ import annotations

import json
from typing import Literal

from . import _native
from .config import DeviceType, DeviceTypeLike, _device_type, _timeout
from .models import DeviceInfo, DongleBoardInfo, DongleInfo


def discover_dongles(*, timeout: float = 10.0) -> list[DongleInfo]:
    """Actively probe eligible receivers and scan boards. Use list_dongles for refresh."""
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
    device_type: DeviceTypeLike = DeviceType.EEG8,
) -> list[DeviceInfo]:
    timeout = _timeout(timeout)
    device_type = _device_type(device_type)
    if transport == "serial":
        # Enumeration does not open ports; entries are candidates, not verified OmniBCI devices.
        return [
            DeviceInfo(port, port, "serial", port, device_type=device_type)
            for port in _native.serial_ports(device_type)
        ]
    if transport == "ble":
        return [
            DeviceInfo(
                id=item["id"],
                name=item["name"],
                transport="ble",
                address=item["address"],
                rssi_dbm=item.get("rssi_dbm"),
                device_type=device_type,
                peripheral_uuid=item.get("peripheral_uuid"),
            )
            for item in json.loads(_native.discover_ble_json(timeout, device_type))
        ]
    if transport == "esb":
        if device_type != DeviceType.EEG32:
            raise ValueError(
                "transport='esb' requires device_type='eeg32' (legacy: 'stm32')"
            )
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
                            device_type=DeviceType.EEG32,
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
                        device_type=DeviceType.EEG32,
                    )
                )
        return devices
    raise ValueError("transport must be serial, ble, or esb")

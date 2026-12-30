"""python examples/discover.py --transport ble"""

import argparse

from omnibci import Board, DeviceType

parser = argparse.ArgumentParser()
parser.add_argument("--transport", choices=("serial", "ble"), default="serial")
parser.add_argument("--device-type", choices=list(DeviceType), default=DeviceType.EEG8)
args = parser.parse_args()
for device in Board.discover(transport=args.transport, device_type=args.device_type):
    if device.transport == "ble":
        print(
            device.device_type,
            device.endpoint,
            device.name,
            f"addr={device.display_address}",
            f"uuid={device.peripheral_uuid}",
            device.rssi_dbm,
        )
    else:
        print(device.device_type, device.endpoint, device.name, device.rssi_dbm)

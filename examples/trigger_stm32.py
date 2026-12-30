"""Send one hardware trigger and read its source timing (EEG-32 or EEG-8 fw 3.x).

Example:
    python examples/trigger_stm32.py serial://COM18 COM23
    python examples/trigger_stm32.py serial://COM5 COM23 --device-type eeg8 --baud-rate 1200

For BLE use the endpoint from Board.discover(device_type=..., transport="ble").
"""

import argparse
import time

from omnibci import Board, TriggerController

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("endpoint")
parser.add_argument("trigger_port")
parser.add_argument("--device-type", choices=("eeg32", "eeg8"), default="eeg32")
parser.add_argument(
    "--baud-rate",
    type=int,
    default=TriggerController.DEFAULT_BAUD_RATE,
    help="10000 for EEG-32 & EEG-8-V2 (default), 1200 for EEG-8-V1",
)
args = parser.parse_args()
with Board.connect(args.endpoint, device_type=args.device_type, timeout=25) as board:
    board.enable_triggers(True)
    with TriggerController(args.trigger_port, baud_rate=args.baud_rate) as trigger:
        board.start()
        try:
            board.read(125, timeout=3)  # establish actual EEG history
            trigger.send(7)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline:
                batch = board.read(timeout=0.5)
                # Retain batch.sequence/source_timestamp_us for later event alignment.
                for event in board.read_triggers():
                    print(event)
        finally:
            board.stop()
            for event in board.read_triggers():
                print("tail", event)

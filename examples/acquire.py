"""python examples/acquire.py serial://COM5 --samples 250 --rate 2000"""

import argparse
from dataclasses import replace

from omnibci import Board

parser = argparse.ArgumentParser()
parser.add_argument("endpoint")
parser.add_argument("--samples", type=int, default=250)
parser.add_argument("--rate", type=int, choices=(250, 500, 1000, 2000), default=None)
args = parser.parse_args()
with Board.connect(args.endpoint) as board:
    print(board.info)
    print("capabilities:", board.capabilities)
    if args.rate is not None:
        board.configure(replace(board.get_config(), sample_rate_hz=args.rate))
    board.start()
    batch = board.read(args.samples, timeout=10)
    board.stop()
    print("microvolts:", batch.eeg_uv)
    print("sample indices:", batch.sample_indices)
    print("quality:", board.snapshot)

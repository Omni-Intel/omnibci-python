"""ESP32 8-channel impedance measurement example.

Examples:
    # Firmware scan on supported boards, per-channel host A9 on older firmware
    python examples/impedance.py serial://COM5

    # Continuous multi-round auto-scan until Ctrl+C
    python examples/impedance.py serial://COM5 --rounds 0

    # Legacy single-shot simultaneous measurement on selected mask
    python examples/impedance.py serial://COM5 --no-auto-scan --mask 0x01 --window-seconds 4.0
"""

from __future__ import annotations

import argparse

from omnibci import Board, impedance


def _format_channel(
    channel: int, value: float | None, is_open: bool, is_clipped: bool
) -> str:
    if is_open:
        suffix = " (clipped)" if is_clipped else ""
        return f"CH{channel}: open{suffix}"
    if value is None:
        return f"CH{channel}: invalid"
    return f"CH{channel}: {value:.1f} kOhm"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("endpoint", help="serial://PORT or ble://KEY")
    parser.add_argument("--mask", type=lambda value: int(value, 0), default=None)
    parser.add_argument("--series-kohm", type=float, default=None)
    parser.add_argument(
        "--timeout",
        type=float,
        default=15.0,
        help="Seconds per firmware round or per host window (default 15, plus up to 6 for firmware EXIT)",
    )
    parser.add_argument(
        "--auto-scan",
        action=argparse.BooleanOptionalAction,
        default=True,
        help="Use firmware scanning when supported, otherwise per-channel host A9. Disable for simultaneous host A9.",
    )
    parser.add_argument(
        "--window-seconds",
        type=float,
        default=None,
        help="Host A9 window in seconds (1.5 per channel or 4.0 with --no-auto-scan). Firmware selects its own window.",
    )
    parser.add_argument(
        "--settle-samples",
        type=int,
        default=impedance.ESP32_SCAN_SETTLE_SAMPLES,
        help="Startup frames discarded per channel during host A9 auto-scan (default 64)",
    )
    parser.add_argument(
        "--open-threshold-kohm",
        type=float,
        default=impedance.ESP32_SCAN_OPEN_KOHM,
        help="Open-electrode threshold in kOhm during auto-scan (default 300.0)",
    )
    parser.add_argument(
        "--rounds",
        type=int,
        default=1,
        help="Number of auto-scan rounds (default: 1; pass 0 to loop until Ctrl+C)",
    )
    args = parser.parse_args()

    with Board.connect(args.endpoint) as board:
        if args.auto_scan:
            window_seconds = (
                impedance.ESP32_SCAN_WINDOW_SECONDS
                if args.window_seconds is None
                else args.window_seconds
            )
            round_index = 0
            try:
                while args.rounds == 0 or round_index < args.rounds:
                    round_index += 1
                    print(f"=== Auto-scan round {round_index} ===")
                    result = board.scan_impedance_esp32(
                        mask=args.mask,
                        series_kohm=args.series_kohm,
                        window_seconds=window_seconds,
                        settle_samples=args.settle_samples,
                        open_threshold_kohm=args.open_threshold_kohm,
                        timeout=args.timeout,
                        on_channel=lambda ch, val, is_open, is_clipped: print(
                            " ", _format_channel(ch, val, is_open, is_clipped)
                        ),
                    )
                    print(
                        f"mask: 0x{result.mask:02X}, series: {result.series_kohm:.2f} kOhm, "
                        f"open: 0x{result.open_mask:02X}, clipped: 0x{result.clipped_mask:02X}, "
                        f"unmeasured: 0x{result.unmeasured_mask:02X}"
                    )
            except KeyboardInterrupt:
                print("\nAuto-scan stopped by user.")
        else:
            window_seconds = 4.0 if args.window_seconds is None else args.window_seconds
            result = board.measure_impedance(
                mask=args.mask,
                series_kohm=args.series_kohm,
                window_seconds=window_seconds,
                timeout=args.timeout,
            )
            print(f"mask: 0x{result.mask:02X}")
            print(f"series: {result.series_kohm:.2f} kOhm")
            for channel, value in enumerate(result.values_kohm, start=1):
                print(channel, "invalid" if value is None else f"{value:.2f} kOhm")
            if result.clipped_mask:
                print(f"clipped: 0x{result.clipped_mask:02X}")
        # 测量后板子保持停止；需要继续采集时显式调用 board.start()。


if __name__ == "__main__":
    main()

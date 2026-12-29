"""Exercise real wheel transitions with pip in a throwaway environment."""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import tempfile
import tomllib
import venv
from importlib.metadata import version
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"][
    "version"
]
BACKENDS = ("eeg8", "eeg32", "emg8", "trigger")
LEGACY_VERSIONS = {"0.3.6", "0.3.7"}


def probe(expected: set[str]) -> None:
    """Run in a fresh isolated process so unloaded modules cannot mask stale files."""
    import omnibci as o

    assert o.__version__ == VERSION
    assert o.available_backends() == [b for b in BACKENDS if b in expected]
    assert not any(name.startswith("_omnibci_") for name in sys.modules)
    assert o.Board and o.FrontendConfig() and o.Stm32Config()
    assert issubclass(o.PartialReadError, o.DeviceTimeoutError)
    for name in BACKENDS:
        assert o.has_backend(name) == (name in expected)
        if name in expected:
            assert version("omnibci-" + name) == VERSION
            if expected == {name}:
                # Exercise each wheel's own enumeration path with no other
                # drivers present. Do not open ports or require a device.
                if name == "trigger":
                    ports = o.TriggerController.available_ports()
                    assert isinstance(ports, list)
                    assert all(isinstance(port, str) for port in ports)
                else:
                    boards = o.Board.discover(transport="serial", device_type=name)
                    assert isinstance(boards, list)
                    assert all(info.device_type == name for info in boards)
            if name == "trigger":
                # Invalid port name: exercise the trigger error path, never send data.
                try:
                    o.TriggerController.connect("invalid/omnibci-missing-port")
                except o.TransportError:
                    pass
                else:
                    raise AssertionError("expected trigger port failure")
            else:
                width = 32 if name == "eeg32" else 8
                assert o.decode_frames(b"", device_type=name).eeg_uv.shape == (0, width)
                if name == "eeg32":
                    dongles = o.Board.list_dongles()
                    assert isinstance(dongles, list)
                    data = (
                        ROOT / "tests/fixtures/stm32-trigger-timing.bin"
                    ).read_bytes()
                    assert [e.code for e in o.decode_triggers(data)] == [0, 7, 7, 255]
        else:
            try:
                if name == "trigger":
                    o.TriggerController.available_ports()
                else:
                    o.Board.discover(device_type=name)
            except o.BackendNotInstalledError as error:
                assert f"omnibci[{name}]" in str(error)
            else:
                raise AssertionError(f"missing driver did not report {name}")
            if name == "eeg32":
                try:
                    o.Board.list_dongles()
                except o.BackendNotInstalledError as error:
                    assert "omnibci[eeg32]" in str(error)
                else:
                    raise AssertionError("list_dongles did not require eeg32")
                try:
                    o.Board.set_usb_rate_pilot(
                        "COM3",
                        expected_uid="11" * 16,
                        expected_sps=250,
                        new_sps=500,
                        controlled_start=True,
                        qualified_pilot=True,
                    )
                except o.BackendNotInstalledError as error:
                    assert "omnibci[eeg32]" in str(error)
                else:
                    raise AssertionError("set_usb_rate_pilot did not require eeg32")
    # Scheme A: cross-product M5/M6 helpers work when either eeg8 or eeg32 is installed.
    imu_reply = bytes(
        [0, 0x13, 1, 1, 1, 2, 4, 1, 0, 0, 0, 0, 7, 0, 0, 0, 8, 0, 0xE8, 3]
    )
    if expected & {"eeg8", "eeg32", "emg8"}:
        status = o.decode_band_imu_status(0x13, imu_reply)
        assert status.state == "On" and status.ranges == (8, 1000)
        try:
            o.check_odmp_manifest_file(b"", b"")
        except ValueError:
            pass
        else:
            raise AssertionError("invalid manifest did not fail with ValueError")
    else:
        for call in (
            lambda: o.decode_band_imu_status(0x13, imu_reply),
            lambda: o.check_odmp_manifest_file(b"", b""),
        ):
            try:
                call()
            except o.BackendNotInstalledError:
                pass
            else:
                raise AssertionError("M5/M6 helper did not require acquisition backend")
    assert {b for b in BACKENDS if "_omnibci_" + b in sys.modules} == expected
    print("Validated", sorted(expected) or "core only", flush=True)


def _previous_version(wheel: Path) -> str:
    match = re.match(r"^omnibci-([0-9]+\.[0-9]+\.[0-9]+)-", wheel.name)
    if not match or match.group(1) not in LEGACY_VERSIONS:
        raise ValueError(f"Unsupported previous wheel version: {wheel.name}")
    return match.group(1)


def transitions(directory: Path, wheels: Path, previous: Path | None) -> None:
    venv.create(directory, with_pip=True)
    python = directory / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

    def run(*args: str | Path) -> None:
        subprocess.run([python, "-I", "-B", *args], check=True, cwd=directory)

    def pip(*args: str | Path) -> None:
        run("-m", "pip", "--disable-pip-version-check", "--quiet", *args)

    def install(spec: str | Path) -> None:
        pip(
            "install",
            "--no-index",
            "--only-binary=:all:",
            "--find-links",
            wheels,
            "--upgrade",
            spec,
        )

    def check(*expected: str) -> None:
        pip("check")
        run(Path(__file__).resolve(), "--probe", *expected)

    def remove(*names: str) -> None:
        pip("uninstall", "-y", *("omnibci-" + name for name in names))

    # Only NumPy comes from the index. All OmniBCI distributions must be local.
    pip("install", "--only-binary=:all:", "numpy==" + version("numpy"))
    install("omnibci")
    check()
    for name in BACKENDS:
        install(f"omnibci[{name}]")
        check(name)
        remove(name)
    install("omnibci[eeg32,trigger]")
    check("eeg32", "trigger")
    install("omnibci[emg8]")
    check("eeg32", "emg8", "trigger")
    install("omnibci[eeg8]")
    check(*BACKENDS)
    remove("eeg32")
    check("eeg8", "emg8", "trigger")
    remove("trigger", "emg8")
    install("omnibci[eeg32]")
    check("eeg8", "eeg32")
    remove("eeg8", "eeg32")
    check()
    pip("uninstall", "-y", "omnibci")
    if previous:
        prev_ver = _previous_version(previous)
        install(previous)
        run(
            "-c",
            "import omnibci as o, pickle, pathlib\n"
            f"assert o.__version__ == {prev_ver!r} and o.Board\n"
            "devices = [o.DeviceInfo('port', 'board', 'serial', 'port', device_type=name) for name in ('esp32', 'stm32')]\n"
            "state = (o.FrontendConfig(), o.Stm32Config(), devices)\n"
            "pathlib.Path('legacy.pkl').write_bytes(pickle.dumps(state))",
        )
    install("omnibci[all]")
    check(*BACKENDS)
    if previous:
        run(
            "-c",
            "import omnibci as o, pickle, pathlib\n"
            "a, b, devices = pickle.loads(pathlib.Path('legacy.pkl').read_bytes())\n"
            "assert a == o.FrontendConfig() and b == o.Stm32Config()\n"
            "for device, kind, width in zip(devices, (o.DeviceType.EEG8, o.DeviceType.EEG32), (8, 32), strict=True):\n"
            "    assert device.device_type is kind\n"
            "    assert device == o.DeviceInfo('port', 'board', 'serial', 'port', device_type=kind)\n"
            "    assert o.decode_frames(b'', device_type=device.device_type).eeg_uv.shape == (0, width)\n"
            "assert not any(pathlib.Path(o.__file__).parent.glob('_native.*'))",
        )
    remove("trigger")
    check("eeg8", "eeg32", "emg8")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--previous", type=Path, help="Matching 0.3.6 or 0.3.7 wheel")
    parser.add_argument("--probe", nargs="*", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.probe is not None:
        probe(set(args.probe))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            transitions(
                Path(tmp),
                args.dist.resolve(),
                args.previous.resolve() if args.previous else None,
            )


if __name__ == "__main__":
    main()

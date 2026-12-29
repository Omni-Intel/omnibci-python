"""Check the actual SDK features selected by each separate wheel build."""

import subprocess
import tomllib
from pathlib import Path

from ci_gate import project_version

EXPECTED = {
    "eeg8": {"esp32"},
    "eeg32": {"stm32", "e73-ble"},
    "emg8": {"emg-ch585"},
    "trigger": {"trigger"},
}


def main() -> None:
    version = project_version()
    core = tomllib.loads(Path("pyproject.toml").read_text("utf-8"))["project"]
    extras = core["optional-dependencies"]
    assert set(extras["all"]) == {f"omnibci-{name}=={version}" for name in EXPECTED}
    for name, wanted in EXPECTED.items():
        directory = Path("backends") / name
        project = tomllib.loads((directory / "pyproject.toml").read_text("utf-8"))[
            "project"
        ]
        assert project["name"] == f"omnibci-{name}"
        assert project["dependencies"] == [f"omnibci=={version}"]
        assert extras[name] == [f"omnibci-{name}=={version}"]
        assert (directory / "LICENSE").read_bytes() == Path("LICENSE").read_bytes()
        output = subprocess.check_output(
            [
                "cargo",
                "tree",
                "--locked",
                "-p",
                f"omnibci-{name}",
                "--edges",
                "normal,build",
                "--prefix",
                "none",
                "--format",
                "{lib}|{f}",
            ],
            encoding="utf-8",
        )
        actual = {
            feature
            for line in output.splitlines()
            if line.startswith("omnibci_sdk|")
            for feature in line.split("|", 1)[1].removesuffix(" (*)").split(",")
        }
        if actual != wanted:
            raise ValueError(f"{name} selects SDK features {actual}, expected {wanted}")
        print(name, sorted(actual))


if __name__ == "__main__":
    main()

"""Skip duplicate branch validation only when its exact version tag is present."""

import os
import subprocess
import tomllib
from pathlib import Path


def project_version() -> str:
    version = tomllib.loads(Path("pyproject.toml").read_text("utf-8"))["project"][
        "version"
    ]
    manifests = [(Path("Cargo.toml"), "package")]
    for name in ("eeg8", "eeg32", "emg8", "trigger"):
        directory = Path("backends") / name
        manifests.extend(
            [
                (directory / "Cargo.toml", "package"),
                (directory / "pyproject.toml", "project"),
            ]
        )
    for path, section in manifests:
        actual = tomllib.loads(path.read_text("utf-8"))[section]["version"]
        if actual != version:
            raise ValueError(f"{path} has version {actual}, expected {version}")
    return version


def should_run():
    if (
        os.environ.get("GITHUB_EVENT_NAME") != "push"
        or os.environ.get("GITHUB_REF_TYPE") != "branch"
    ):
        return True
    python_version = project_version()
    tags = subprocess.check_output(
        ["git", "tag", "--points-at", os.environ["GITHUB_SHA"]], text=True
    ).splitlines()
    return f"v{python_version}" not in tags


if __name__ == "__main__":
    print(f"should_run={str(should_run()).lower()}")

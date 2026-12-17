"""Check every Python source and stub tracked by the parent repository."""

import os
import subprocess
import sys


def main() -> None:
    paths = subprocess.check_output(["git", "ls-files", "-z", "--", "*.py", "*.pyi"])
    files = [os.fsdecode(path) for path in paths.split(b"\0") if path]
    if not files:
        raise SystemExit("No tracked Python files found. Run from the repository root.")
    for args in (["check"], ["format", "--check"]):
        subprocess.run([sys.executable, "-m", "ruff", *args, "--", *files], check=True)


if __name__ == "__main__":
    main()

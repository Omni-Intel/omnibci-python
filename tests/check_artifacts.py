"""Audit package boundaries and release completeness before publishing wheels."""

import argparse
import email
import re
import tarfile
import tomllib
import zipfile
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
PROJECT = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))["project"]
VERSION = PROJECT["version"]
BACKENDS = ("eeg8", "eeg32", "emg8", "trigger")
DISTRIBUTIONS = {"omnibci", *(f"omnibci_{name}" for name in BACKENDS)}
CORE_FILES = {
    path.relative_to(ROOT / "python").as_posix()
    for path in (ROOT / "python/omnibci").rglob("*")
    if path.suffix in {".py", ".pyi", ".typed"} and path.is_file()
}
PLATFORMS = {
    "win_amd64",
    "win_arm64",
    "manylinux_2_28_x86_64",
    "manylinux_2_28_aarch64",
    "macosx_x86_64",
    "macosx_arm64",
}


def check_lock_sources() -> None:
    lock = tomllib.loads((ROOT / "uv.lock").read_text("utf-8"))
    for package in lock["package"]:
        registry = package["source"].get("registry")
        if registry is None:
            continue
        assert registry == "https://pypi.org/simple", (package["name"], registry)
        files = list(package.get("wheels", []))
        if "sdist" in package:
            files.append(package["sdist"])
        for file in files:
            url = file["url"]
            assert url.startswith("https://files.pythonhosted.org/"), url


def audit_paths(names: set[str]) -> None:
    for name in names:
        path = PurePosixPath(name)
        assert not path.is_absolute() and ".." not in path.parts, name
        assert path.name.lower() != "agents.md", name
        assert not name.endswith((".pdb", ".pyc")), name
        for part in path.parts:
            assert part not in (".git", "__pycache__", "target", "artifacts"), name
            assert not part.startswith(".venv"), name


def check_wheel(path: Path) -> tuple[str, str]:
    dist, version, python, abi, platform = path.stem.split("-")
    assert dist in DISTRIBUTIONS and version == VERSION, path
    with zipfile.ZipFile(path) as archive:
        names = {item.filename for item in archive.infolist() if not item.is_dir()}
        audit_paths(names)
        info = f"{dist}-{version}.dist-info"
        wheel = email.message_from_bytes(archive.read(f"{info}/WHEEL"))
        assert f"{python}-{abi}-{platform}" in wheel.get_all("Tag", []), path
        pure = "true" if dist == "omnibci" else "false"
        assert wheel.get("Root-Is-Purelib", "").lower() == pure, path
        meta = email.message_from_bytes(archive.read(f"{info}/METADATA"))
        assert meta["Name"].replace("-", "_") == dist and meta["Version"] == VERSION
        assert meta["Description-Content-Type"] and meta.get_payload().strip(), path
        assert f"{info}/licenses/LICENSE" in names
    payload = {name for name in names if not name.startswith(f"{info}/")}
    if dist == "omnibci":
        assert (python, abi, platform) == ("py3", "none", "any")
        assert {
            "omnibci/py.typed",
            "omnibci/_native/__init__.pyi",
            "omnibci/__init__.py",
        } <= payload
        assert payload == CORE_FILES, payload ^ CORE_FILES
        assert set(BACKENDS) | {"all"} <= set(meta.get_all("Provides-Extra", []))
    else:
        assert (python, abi) == ("cp311", "abi3")
        assert meta.get_all("Requires-Dist") == [f"omnibci=={VERSION}"]
        suffix = ".pyd" if platform.startswith("win_") else ".so"
        assert any(
            name.startswith(f"_{dist}/") and name.endswith(suffix) for name in payload
        )
        assert all(
            name.startswith((f"_{dist}/", f"{dist}.libs/", f"_{dist}.libs/"))
            for name in payload
        ), payload
    return dist, platform


def check_source(path: Path) -> str:
    dist = path.name.removesuffix(f"-{VERSION}.tar.gz")
    assert dist in DISTRIBUTIONS, path
    with tarfile.open(path) as archive:
        prefix = f"{dist}-{VERSION}/"
        members = [member for member in archive if not member.isdir()]
        assert all(
            member.isfile() and member.name.startswith(prefix) for member in members
        )
        names = {member.name.removeprefix(prefix) for member in members}
    audit_paths(names)
    assert {"pyproject.toml", "LICENSE", "PKG-INFO"} <= names
    assert not any(
        name.endswith((".pyd", ".so", ".dll", ".exe", ".dylib")) for name in names
    )
    if dist == "omnibci":
        files = {n.removeprefix("python/") for n in names if n.startswith("python/")}
        assert files == CORE_FILES, files ^ CORE_FILES
        assert not any(name.startswith(("backends/", "sdk/", "src/")) for name in names)
    else:
        kind = dist.removeprefix("omnibci_")
        assert {
            "build.rs",
            "Cargo.lock",
            "sdk/src/session.rs",
            "src/lib.rs",
            f"backends/{kind}/src/lib.rs",
        } <= names
        assert not any(name.startswith("python/") for name in names)
        assert all(
            name.startswith(f"backends/{kind}/")
            for name in names
            if name.startswith("backends/")
        )
    return dist


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dist", type=Path, default=ROOT / "dist")
    parser.add_argument("--source", action="store_true")
    parser.add_argument("--release-tag")
    args = parser.parse_args()
    if args.source:
        check_lock_sources()
        files = list(args.dist.glob("*.tar.gz"))
        assert (
            len(files) == len(DISTRIBUTIONS)
            and {check_source(path) for path in files} == DISTRIBUTIONS
        )
        print(f"Validated {len(DISTRIBUTIONS)} source distributions")
        return
    files = list(args.dist.glob("*.whl"))
    tags = [check_wheel(path) for path in files]
    assert {dist for dist, _ in tags} == DISTRIBUTIONS
    if args.release_tag:
        assert re.fullmatch(
            r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", args.release_tag
        )
        assert args.release_tag == f"v{VERSION}"
        assert len(files) == 1 + 6 * len(BACKENDS), files
        for family in BACKENDS:
            platforms = [p for d, p in tags if d == f"omnibci_{family}"]
            assert len(platforms) == 6
            for platform in PLATFORMS:
                pattern = platform.replace("macosx_", r"macosx_\d+_\d+_")
                assert sum(bool(re.fullmatch(pattern, p)) for p in platforms) == 1, (
                    family,
                    platform,
                )
    else:
        assert len(files) == len(DISTRIBUTIONS) and len({p for _, p in tags}) == 2, (
            files
        )
    print(f"Validated {len(files)} wheels at {VERSION}")


if __name__ == "__main__":
    main()

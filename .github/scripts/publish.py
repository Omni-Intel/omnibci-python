"""Bind both Python indexes to one immutable set of GitHub Release wheels."""

import argparse
import hashlib
import json
import os
import re
import shutil
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

INDEXES = {"testpypi": "https://test.pypi.org", "pypi": "https://pypi.org"}
COUNTS = {
    "omnibci": 1,
    "omnibci-eeg8": 6,
    "omnibci-eeg32": 6,
    "omnibci-emg8": 6,
    "omnibci-trigger": 6,
}


def digest(manifest):
    data = json.dumps(manifest, sort_keys=True, separators=(",", ":")).encode()
    return hashlib.sha256(data).hexdigest()


def inventory(directory, version):
    groups = {name: {} for name in COUNTS}
    for path in directory.iterdir():
        if not path.is_file() or path.suffix != ".whl" or path.is_symlink():
            raise ValueError(f"Unexpected release asset: {path.name}")
        dist, actual, _ = path.name.split("-", 2)
        name = dist.replace("_", "-")
        if name not in groups or actual != version:
            raise ValueError(f"Unexpected distribution or version: {path.name}")
        groups[name][path.name] = hashlib.sha256(path.read_bytes()).hexdigest()
    if {name: len(files) for name, files in groups.items()} != COUNTS:
        raise ValueError("Expected one core wheel and six wheels per backend")
    return groups


def check_release(release, tag, manifest, expected):
    if digest(manifest) != expected:
        raise ValueError("Wheel digest differs from the tag build")
    if release["tagName"] != tag or release["isDraft"] or release["isPrerelease"]:
        raise ValueError("Expected a stable release for the requested tag")
    assets = {a["name"]: a["digest"] for a in release["assets"]}
    hashes = {n: "sha256:" + h for files in manifest.values() for n, h in files.items()}
    if assets != hashes or len(release["assets"]) != len(hashes):
        raise ValueError("GitHub Release file list or SHA256 mismatch")


def metadata(url):
    try:
        with urlopen(url, timeout=30) as response:
            return json.load(response)
    except HTTPError as error:
        if error.code == 404:
            return None
        raise


def published(index, package, version, fetch=metadata):
    base = f"{INDEXES[index]}/pypi/{package}"
    release = fetch(f"{base}/{version}/json")
    if release is None:
        # The per-version URL can still return a cached 404 after an upload.
        project = fetch(f"{base}/json")
        files = [] if project is None else project["releases"].get(version, [])
    else:
        files = release["urls"]
    if any(f.get("yanked") for f in files):
        raise ValueError(f"Yanked files on {index} for {package}")
    return {f["filename"]: f["digests"]["sha256"] for f in files}


def missing(manifest, index, version, lookup=published):
    pending = {}
    for package, hashes in manifest.items():
        existing = lookup(index, package, version)
        if not existing.items() <= hashes.items():
            raise ValueError(f"Unexpected files or hashes on {index} for {package}")
        names = hashes.keys() - existing.keys()
        if names:
            pending[package] = sorted(names)
    return pending


def stage(directory, destination, manifest, index, version, lookup=published):
    matrix = []
    for package, names in missing(manifest, index, version, lookup).items():
        folder = destination / index / package
        folder.mkdir(parents=True)
        for name in names:
            shutil.copyfile(directory / name, folder / name)
        environment = index + package.removeprefix("omnibci")
        matrix.append({"package": package, "environment": environment})
        print(index, package, len(names), "wheels")
    return matrix


def verify(manifest, index, version, lookup=published, delays=(0, 5, 15, 30, 60, 90)):
    for delay in delays:
        if delay:
            time.sleep(delay)
        try:
            pending = missing(manifest, index, version, lookup)
        except (URLError, TimeoutError) as error:
            print(error)
            continue
        if not pending:
            print(f"Verified all {sum(COUNTS.values())} wheels on {index}")
            return
        print(f"Waiting for {index}: {pending}")
    raise RuntimeError(f"Could not verify all wheels on {index}")


def requirements(manifest, version):
    # pip chooses the current platform's wheel, but only a verified hash is valid.
    for name, hashes in manifest.items():
        pins = " ".join(f"--hash=sha256:{h}" for h in hashes.values())
        yield f"{name}=={version} {pins}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["digest", "stage", "testpypi", "pypi"])
    args = parser.parse_args()
    tag = (
        os.environ["RELEASE_TAG"]
        if args.command != "digest"
        else os.environ["GITHUB_REF_NAME"]
    )
    if not re.fullmatch(r"v(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)", tag):
        raise ValueError("Expected a stable vX.Y.Z tag")
    version = tag[1:]
    dist = Path("dist")
    staged = Path("staged")
    record = staged / "manifest.json"
    if args.command == "digest":
        print(digest(inventory(dist, version)))
        return
    expected = os.environ["RELEASE_DIGEST"]
    if args.command == "stage":
        manifest = inventory(dist, version)
        release = json.loads(Path("release.json").read_text("utf-8"))
        check_release(release, tag, manifest, expected)
        staged.mkdir()
        record.write_text(json.dumps(manifest), "utf-8")
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as output:
            for index in INDEXES:
                matrix = stage(dist, staged, manifest, index, version)
                print(f"{index}={json.dumps(matrix)}", file=output)
        return

    manifest = json.loads(record.read_text("utf-8"))
    if digest(manifest) != expected:
        raise ValueError("Untrusted verification manifest")
    verify(manifest, args.command, version)
    Path("pins.txt").write_text("".join(requirements(manifest, version)), "utf-8")


if __name__ == "__main__":
    main()

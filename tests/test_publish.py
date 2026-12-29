"""Exercise the release handoff without credentials or uploads."""

import hashlib
import runpy
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError

import pytest

scripts = Path(__file__).parents[1] / ".github/scripts"
pub = SimpleNamespace(**runpy.run_path(str(scripts / "publish.py")))
gate = SimpleNamespace(**runpy.run_path(str(scripts / "ci_gate.py")))
VERSION = "1.2.3"


@pytest.fixture
def wheels(tmp_path):
    directory = tmp_path / "dist"
    directory.mkdir()
    for name, count in pub.COUNTS.items():
        for i in range(count):
            file = directory / f"{name.replace('-', '_')}-{VERSION}-{i}.whl"
            file.write_bytes(file.name.encode())
    return directory, pub.inventory(directory, VERSION)


def test_release_identity(wheels):
    directory, manifest = wheels
    assets = [
        {
            "name": file.name,
            "digest": "sha256:" + hashlib.sha256(file.read_bytes()).hexdigest(),
        }
        for file in directory.iterdir()
    ]
    tag = "v" + VERSION
    release = dict(tagName=tag, isDraft=False, isPrerelease=False, assets=assets)
    expected = pub.digest(manifest)
    pub.check_release(release, tag, manifest, expected)
    assert pub.digest(dict(reversed(list(manifest.items())))) == expected
    for change in (
        dict(tagName="v0.0.0"),
        dict(isDraft=True),
        dict(isPrerelease=True),
        dict(assets=assets[1:]),
    ):
        with pytest.raises(ValueError):
            pub.check_release(release | change, tag, manifest, expected)
    assets[0]["digest"] = "sha256:wrong"
    with pytest.raises(ValueError, match="SHA256"):
        pub.check_release(release, tag, manifest, expected)
    next(directory.iterdir()).write_bytes(b"modified")
    with pytest.raises(ValueError, match="tag build"):
        pub.check_release(release, tag, pub.inventory(directory, VERSION), expected)
    with pytest.raises(ValueError):
        pub.inventory(directory, "2.0.0")
    (directory / "private.tar.gz").touch()
    with pytest.raises(ValueError, match="Unexpected"):
        pub.inventory(directory, VERSION)


@pytest.mark.parametrize("index", ["testpypi", "pypi"])
def test_isolation_resume_and_verification(tmp_path, wheels, index):
    directory, manifest = wheels
    remote = {name: {} for name in manifest}

    def lookup(site, package, version):
        assert (site, version) == (index, VERSION)
        return remote[package]

    staged = tmp_path / "staged"
    matrix = pub.stage(directory, staged, manifest, index, VERSION, lookup)
    assert {job["environment"] for job in matrix} == {
        index,
        index + "-eeg8",
        index + "-eeg32",
        index + "-emg8",
        index + "-trigger",
    }
    for job in matrix:
        name = job["package"]
        assert {p.name for p in (staged / index / name).iterdir()} == set(
            manifest[name]
        )
        remote[name] = manifest[name].copy()
    assert pub.stage(directory, staged, manifest, index, VERSION, lookup) == []
    pub.verify(manifest, index, VERSION, lookup, (0,))
    name, digest = remote["omnibci-eeg8"].popitem()
    assert pub.missing(manifest, index, VERSION, lookup) == {"omnibci-eeg8": [name]}
    with pytest.raises(RuntimeError):
        pub.verify(manifest, index, VERSION, lookup, (0,))
    remote["omnibci-eeg8"][name] = "conflict"
    with pytest.raises(ValueError, match="hashes"):
        pub.verify(manifest, index, VERSION, lookup, (0,))
    remote["omnibci-eeg8"][name] = digest
    remote["omnibci"]["extra.tar.gz"] = digest
    with pytest.raises(ValueError):
        pub.missing(manifest, index, VERSION, lookup)
    pins = list(pub.requirements(manifest, VERSION))
    assert len(pins) == 5 and "".join(pins).count("--hash=sha256:") == 25


def test_stale_404_yanked_and_network_errors():
    file = {"filename": "core.whl", "digests": {"sha256": "abc"}}
    responses = {
        "https://test.pypi.org/pypi/omnibci/json": {"releases": {VERSION: [file]}}
    }
    assert pub.published("testpypi", "omnibci", VERSION, responses.get) == {
        "core.whl": "abc"
    }
    assert pub.published("pypi", "omnibci", VERSION, responses.get) == {}
    file["yanked"] = True
    with pytest.raises(ValueError, match="Yanked"):
        pub.published("testpypi", "omnibci", VERSION, responses.get)

    def unavailable(url):
        raise HTTPError(url, 503, "unavailable", {}, None)

    with pytest.raises(HTTPError):
        pub.published("pypi", "omnibci", VERSION, unavailable)


@pytest.mark.parametrize(
    "event,ref",
    [("push", "tag"), ("pull_request", "branch"), ("workflow_dispatch", "branch")],
)
def test_non_branch_push_always_runs(event, ref, monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", event)
    monkeypatch.setenv("GITHUB_REF_TYPE", ref)
    assert gate.should_run()


def test_branch_gate_only_skips_exact_version_on_this_commit(monkeypatch):
    monkeypatch.setenv("GITHUB_EVENT_NAME", "push")
    monkeypatch.setenv("GITHUB_REF_TYPE", "branch")
    monkeypatch.setenv("GITHUB_SHA", "abc")
    monkeypatch.setitem(gate.should_run.__globals__, "project_version", lambda: VERSION)

    def tags(command, text):
        assert command == ["git", "tag", "--points-at", "abc"]
        return output

    monkeypatch.setattr(gate.subprocess, "check_output", tags)
    for output in ("", "v1.2.4\n", "other\n"):
        assert gate.should_run()
    output = "other\nv1.2.3\n"
    assert not gate.should_run()


def test_gate_rejects_mismatched_backend_version(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for directory in (
        Path("."),
        *(Path("backends") / name for name in ("eeg8", "eeg32", "emg8", "trigger")),
    ):
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "pyproject.toml").write_text(f'[project]\nversion = "{VERSION}"')
        (directory / "Cargo.toml").write_text(f'[package]\nversion = "{VERSION}"')
    assert gate.project_version() == VERSION
    Path("backends/trigger/Cargo.toml").write_text('[package]\nversion = "1.2.4"')
    with pytest.raises(ValueError, match="1.2.4"):
        gate.project_version()

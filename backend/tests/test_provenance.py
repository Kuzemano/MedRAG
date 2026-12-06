"""Provenance (data-model §3.5): what code and environment produced an artifact, without private details."""

import getpass
import re
import socket
import tomllib
from pathlib import Path

import pytest

from medrag.artifacts import provenance
from medrag.artifacts.identity import canonical_json
from medrag.artifacts.provenance import PINNED_LIBRARIES, collect_provenance, git_state, library_versions
from medrag.config import REPO_ROOT


def test_pinned_library_list_matches_pyproject():
    """Every exact (==) pin in pyproject.toml is recorded in provenance, and nothing else claims to be pinned."""
    pyproject = tomllib.loads((REPO_ROOT / "backend" / "pyproject.toml").read_text(encoding="utf-8"))
    pinned = {
        re.split(r"[\[=<>!~ ]", dependency, maxsplit=1)[0]
        for dependency in pyproject["project"]["dependencies"]
        if "==" in dependency
    }
    assert pinned == set(PINNED_LIBRARIES)


def test_library_versions_are_the_installed_ones():
    versions = library_versions()
    assert set(versions) == set(PINNED_LIBRARIES)
    assert versions["docling"] == "2.154.0"
    assert library_versions(("surely-not-a-real-package",)) == {"surely-not-a-real-package": "not installed"}


def test_git_state_in_this_repository():
    state = git_state()
    if state["git_commit"] == "unknown":
        pytest.skip("git is not available here")
    assert re.fullmatch(r"[0-9a-f]{40}", state["git_commit"])
    assert isinstance(state["git_dirty"], bool)


def test_git_state_outside_a_repository(tmp_path):
    assert git_state(tmp_path) == {"git_commit": "unknown", "git_dirty": "unknown"}


def test_git_missing_is_unknown_not_an_error(monkeypatch):
    def no_git(*args, **kwargs):
        raise FileNotFoundError("git")

    monkeypatch.setattr(provenance.subprocess, "run", no_git)
    assert git_state() == {"git_commit": "unknown", "git_dirty": "unknown"}


def test_collect_provenance_fields():
    record = collect_provenance(device="cpu", extra={"duration_s": 1.5, "model_revision": "abc"})
    assert {"git_commit", "git_dirty", "python", "platform", "libraries", "device", "duration_s"} <= set(record)
    assert record["device"] == "cpu" and "gpu" not in record
    assert record["model_revision"] == "abc"
    canonical_json(record)  # storable as canonical JSON


def test_extra_fields_cannot_overwrite_standard_ones():
    with pytest.raises(ValueError, match="overwrite"):
        collect_provenance(extra={"git_commit": "fake"})


def test_no_host_name_user_name_or_home_path():
    """Provenance is shared with the other developers: nothing that identifies the machine or the person."""
    text = canonical_json(collect_provenance(device="cpu")).lower()
    forbidden = [socket.gethostname().lower(), str(Path.home()).lower(), str(REPO_ROOT).lower()]
    try:
        forbidden.append(getpass.getuser().lower())
    except OSError:
        pass
    for value in forbidden:
        if len(value) >= 3:  # very short names would match by accident
            assert value not in text, value

"""Provenance: the code and environment a build, revision or evaluation ran with (D3, data-model §3.5).

Recorded as JSON in artifact_builds, experiment_revisions and eval_runs. Deliberately contains no host names,
user names or absolute paths: provenance is shared with the other developers.
"""

from __future__ import annotations

import platform
import subprocess
from collections.abc import Mapping
from importlib import metadata
from pathlib import Path
from typing import Any

from medrag.config import REPO_ROOT

# The libraries pinned exactly (==) in backend/pyproject.toml because they change parsed text, chunk boundaries,
# token counts, page counts or vectors. tests/test_provenance.py checks this list against pyproject.toml.
PINNED_LIBRARIES = (
    "docling",
    "docling-core",
    "pypdfium2",
    "sentence-transformers",
    "sqlite-vec",
    "torch",
    "torchvision",
    "transformers",
)

# What counts as "the code" for the uncommitted-changes flag: the package and its locked dependencies.
# Uncommitted edits to docs or tests do not change results, so they do not mark a build as dirty.
CODE_PATHS = ("backend/src", "backend/pyproject.toml", "backend/uv.lock")

UNKNOWN = "unknown"


def library_versions(names: tuple[str, ...] = PINNED_LIBRARIES) -> dict[str, str]:
    versions = {}
    for name in names:
        try:
            versions[name] = metadata.version(name)
        except metadata.PackageNotFoundError:
            versions[name] = "not installed"
    return versions


def _git(args: list[str], repo_root: Path) -> str | None:
    """Output of a git command, or None if git is missing, the directory is not a repository, or it fails."""
    try:
        result = subprocess.run(
            ["git", "-C", str(repo_root), *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def git_state(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """{"git_commit": sha or "unknown", "git_dirty": bool or "unknown"}.

    `git_dirty` is true when the code (CODE_PATHS) has uncommitted changes, including new untracked files there.
    Results from dirty or unknown code are allowed, and flagged when results are compared.
    """
    commit = _git(["rev-parse", "HEAD"], repo_root)
    status = _git(["status", "--porcelain", "--untracked-files=normal", "--", *CODE_PATHS], repo_root)
    return {
        "git_commit": commit.strip() if commit else UNKNOWN,
        "git_dirty": bool(status.strip()) if status is not None else UNKNOWN,
    }


def _gpu_name() -> str | None:
    try:
        import torch

        return torch.cuda.get_device_name(0) if torch.cuda.is_available() else None
    except Exception:  # provenance must never make a build fail
        return None


def collect_provenance(
    device: str | None = None,
    extra: Mapping[str, Any] | None = None,
    repo_root: Path = REPO_ROOT,
) -> dict[str, Any]:
    """Provenance for one build or run. `device` is the resolved device ("cpu", "cuda", ...) when the step uses
    one; the GPU's model name is added for "cuda". `extra` adds step-specific fields such as model_revision or
    duration_s."""
    provenance: dict[str, Any] = {
        **git_state(repo_root),
        "python": platform.python_version(),
        "platform": platform.platform(terse=True),
        "libraries": library_versions(),
    }
    if device is not None:
        provenance["device"] = device
        if device == "cuda":
            provenance["gpu"] = _gpu_name() or UNKNOWN
    if extra:
        overlap = set(extra) & set(provenance)
        if overlap:
            raise ValueError(f"extra provenance fields would overwrite standard ones: {sorted(overlap)}")
        provenance.update(extra)
    return provenance

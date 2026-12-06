"""Environment settings: where the data lives, who is working, and which device to run on.

Only facts about the machine / environment belong here. Experiment parameters (chunk size, embedding
model, top-k, ...) deliberately do not: they will live in experiment YAML files (Phase 4), so that an
environment variable can never silently change an experiment's results.

Every setting can be overridden with an environment variable (see .env.example):

    MEDRAG_ENV        name of the environment, informational   (default: development)
    MEDRAG_DATA_DIR   root of pdfs/, artifacts/ and the databases (default: <repo>/data)
    MEDRAG_DEVELOPER  your developer name, recorded as created_by (required by commands that write)
    MEDRAG_DB         legacy pipeline database                  (default: <data dir>/medrag.db)
    MEDRAG_DEVICE     auto | cpu | cuda | mps                   (default: auto)

The two databases of the new design, workspace.db and production.db, always live directly in the data
directory. They deliberately have no separate path variables: one root means the two files can never end
up pointing at the same place, or at another developer's copy.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[3]  # backend/src/medrag/config.py -> <repo>

DEVICES = ("auto", "cpu", "cuda", "mps")

DEVELOPER_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


class ConfigError(ValueError):
    """A setting is missing or invalid. The message says which variable to set."""


@dataclass(frozen=True)
class Settings:
    environment: str
    data_dir: Path
    database_path: Path  # legacy pipeline database (storage/db.py); retired in Phase 4
    device: str  # as requested; turn it into a usable device with resolve_device()
    developer: str | None = None  # None if MEDRAG_DEVELOPER is unset; see require_developer()

    @property
    def pdf_dir(self) -> Path:
        return self.data_dir / "pdfs"

    @property
    def parsed_dir(self) -> Path:
        return self.data_dir / "parsed"

    @property
    def workspace_db(self) -> Path:
        return self.data_dir / "workspace.db"

    @property
    def production_db(self) -> Path:
        return self.data_dir / "production.db"

    @property
    def artifacts_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def backups_dir(self) -> Path:
        return self.data_dir / "backups"

    def require_developer(self) -> str:
        """The developer name, for commands that record who did something. Unset is an error, not a default."""
        if self.developer is None:
            raise ConfigError(
                "MEDRAG_DEVELOPER is not set. Set it to your developer name (lowercase letters, digits, '-', '_'), "
                "e.g. MEDRAG_DEVELOPER=dev1"
            )
        return self.developer


def load_settings(env: Mapping[str, str] | None = None) -> Settings:
    """Read the settings from `env` (default: the process environment). Read at call time, not import time."""
    env = os.environ if env is None else env
    data_dir = Path(env.get("MEDRAG_DATA_DIR") or REPO_ROOT / "data").expanduser().resolve()
    database_path = Path(env.get("MEDRAG_DB") or data_dir / "medrag.db").expanduser().resolve()
    device = (env.get("MEDRAG_DEVICE") or "auto").strip().lower()
    if device not in DEVICES:
        raise ConfigError(f"MEDRAG_DEVICE={device!r} is not one of {', '.join(DEVICES)}")
    developer = (env.get("MEDRAG_DEVELOPER") or "").strip() or None
    if developer is not None and not DEVELOPER_PATTERN.fullmatch(developer):
        raise ConfigError(
            f"MEDRAG_DEVELOPER={developer!r} is not a valid developer name: use lowercase letters, digits, "
            "'-' and '_', starting with a letter or digit, at most 64 characters"
        )
    settings = Settings(
        environment=env.get("MEDRAG_ENV") or "development",
        data_dir=data_dir,
        database_path=database_path,
        device=device,
        developer=developer,
    )
    if database_path in (settings.workspace_db, settings.production_db):
        # the legacy pipeline would add its own tables to the file
        raise ConfigError(f"MEDRAG_DB must not point at {database_path.name}: it is for the legacy pipeline only")
    return settings


def resolve_device(requested: str = "auto") -> str:
    """Turn a requested device into one that exists on this machine.

    "auto" picks cuda, then mps, then cpu. An explicitly requested device that is not available is an
    error rather than a silent fallback, so a run never quietly takes 20x longer on the CPU.
    """
    if requested not in DEVICES:
        raise ValueError(f"device {requested!r} is not one of {', '.join(DEVICES)}")
    if requested == "cpu":
        return "cpu"

    import torch  # imported lazily: reading settings must not load torch

    available = {
        "cuda": torch.cuda.is_available(),
        "mps": bool(getattr(torch.backends, "mps", None)) and torch.backends.mps.is_available(),
    }
    if requested == "auto":
        return next((name for name, ok in available.items() if ok), "cpu")
    if not available[requested]:
        raise RuntimeError(f"device {requested!r} was requested but is not available here; use 'auto' or 'cpu'")
    return requested

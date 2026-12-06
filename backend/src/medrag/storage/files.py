"""Artifact file store: bulky artifact content (Docling JSON, vectors, FAISS indexes) as files under data/artifacts/.

Files are content-addressed by artifact ID (`artifacts/<category>/<artifact id><suffix>`), written once and then
never changed (architecture §4.4):

- written to a temporary file in the same directory, hashed, then renamed into place, so a crash never leaves a
  half-written file under the final name;
- made read-only after writing;
- storing the same content twice is a no-op; storing *different* content under an existing name is an error,
  never an overwrite;
- re-hashed when loaded (rule V14): a file that no longer matches its recorded hash is an error, never rebuilt
  silently.

Both databases refer to the same files: importing an artifact copies its rows, not its files (D14).
Paths are stored relative to the data directory with '/' separators, so they are the same on every machine.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import stat
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from medrag.artifacts.identity import sha256_file

ROOT = "artifacts"
_CATEGORY = re.compile(r"[a-z][a-z_]*")
_SUFFIX = re.compile(r"(\.[a-z0-9]+)+")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_CHUNK = 1 << 20


class FileIntegrityError(RuntimeError):
    """A stored file is missing, differs from its recorded hash, or would be overwritten with other content."""


@dataclass(frozen=True)
class StoredFile:
    path: str  # relative to the data directory, '/' separators: artifacts/parses/<id>.json
    sha256: str
    bytes: int


def artifact_path(category: str, artifact_id: str, suffix: str) -> str:
    """The relative path of an artifact's file, e.g. artifact_path("parses", id, ".json")."""
    if not _CATEGORY.fullmatch(category):
        raise ValueError(f"invalid file category {category!r}")
    if not _UUID.fullmatch(artifact_id):
        raise ValueError(f"artifact files are named by artifact ID (a lowercase UUID), got {artifact_id!r}")
    if not _SUFFIX.fullmatch(suffix):
        raise ValueError(f"invalid file suffix {suffix!r}")
    return f"{ROOT}/{category}/{artifact_id}{suffix}"


class ArtifactFileStore:
    def __init__(self, data_dir: Path):
        self.data_dir = Path(data_dir).resolve()

    def absolute(self, relative: str) -> Path:
        """The file's location on this machine. Only paths inside data/artifacts/ are accepted."""
        posix = PurePosixPath(relative)
        if "\\" in relative or posix.is_absolute() or ".." in posix.parts or posix.parts[:1] != (ROOT,):
            raise ValueError(f"artifact file paths must be relative and inside {ROOT}/, got {relative!r}")
        return self.data_dir.joinpath(*posix.parts)

    # ------------------------------------------------------------------ writing

    def put_bytes(self, relative: str, data: bytes) -> StoredFile:
        return self._put(relative, lambda handle: handle.write(data))

    def put_file(self, relative: str, source: Path) -> StoredFile:
        """Copy `source` into the store (streamed, for large files)."""

        def copy(handle: BinaryIO) -> None:
            with open(source, "rb") as src:
                shutil.copyfileobj(src, handle, _CHUNK)

        return self._put(relative, copy)

    def _put(self, relative: str, write: Callable[[BinaryIO], object]) -> StoredFile:
        target = self.absolute(relative)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            with open(temporary, "xb") as handle:
                write(handle)
                handle.flush()
                os.fsync(handle.fileno())
            stored = StoredFile(relative, sha256_file(temporary), temporary.stat().st_size)
            if target.exists():
                existing = StoredFile(relative, sha256_file(target), target.stat().st_size)
                if existing != stored:
                    raise FileIntegrityError(
                        f"{relative} already exists with different content (sha256 {existing.sha256[:12]}, "
                        f"new {stored.sha256[:12]}). Artifact files are never overwritten."
                    )
                return existing  # same content already stored
            temporary.rename(target)
        finally:
            temporary.unlink(missing_ok=True)
        _make_read_only(target)
        return stored

    # ------------------------------------------------------------------ reading and checking

    def verify(self, stored: StoredFile) -> Path:
        """Check that the file exists and matches its recorded size and SHA-256; return its absolute path."""
        path = self.absolute(stored.path)
        if not path.is_file():
            raise FileIntegrityError(f"{stored.path} is missing (expected sha256 {stored.sha256[:12]}).")
        size = path.stat().st_size
        if size != stored.bytes:
            raise FileIntegrityError(f"{stored.path} has {size} bytes, {stored.bytes} were recorded.")
        actual = sha256_file(path)
        if actual != stored.sha256:
            raise FileIntegrityError(
                f"{stored.path} does not match its recorded hash (sha256 {actual[:12]}, recorded "
                f"{stored.sha256[:12]}). The file was changed or corrupted; it is not rebuilt automatically."
            )
        return path

    def read_bytes(self, stored: StoredFile) -> bytes:
        """The file's content, checked against the recorded hash (read once, hashed in memory)."""
        path = self.absolute(stored.path)
        if not path.is_file():
            raise FileIntegrityError(f"{stored.path} is missing (expected sha256 {stored.sha256[:12]}).")
        data = path.read_bytes()
        if len(data) != stored.bytes or hashlib.sha256(data).hexdigest() != stored.sha256:
            raise FileIntegrityError(f"{stored.path} does not match its recorded size and hash.")
        return data


def _make_read_only(path: Path) -> None:
    """Read-only for everyone (on Windows: the read-only attribute). A guard against accidents, not security."""
    mode = path.stat().st_mode
    path.chmod(mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))

"""Identity: canonical JSON, content hashes, artifact IDs and recipe fingerprints (docs/data-model.md §3).

Everything here is a pure function of its arguments, so the same content gets the same ID on every machine
(D13). The rules are fixed: changing NAMESPACE, the canonical JSON form or a key string below would change
every ID ever computed. tests/test_identity.py pins known values so that such a change cannot go unnoticed.
"""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Any

# Fixed forever: changing it changes every ID.
NAMESPACE = uuid.uuid5(uuid.NAMESPACE_URL, "medrag:artifacts:v1")

ARTIFACT_TYPES = (
    "document_version",
    "parse",
    "chunk_set",
    "embedding_set",
    "sparse_index",
    "dense_index",
    "retrieval_config",
    "rerank_config",
    "eval_set",
)

PACKAGE_ROOT = Path(__file__).resolve().parents[1]  # .../src/medrag

_HEX = frozenset("0123456789abcdef")


# --------------------------------------------------------------------------- canonical JSON and hashing


def canonical_json(value: Any) -> str:
    """The one JSON form that is hashed and stored: sorted keys, no whitespace, UTF-8 text kept as is.

    NaN and infinity are rejected (they have no JSON form, and json.dumps would write non-standard tokens).
    Strings are not Unicode-normalized: content is hashed exactly as produced.
    """
    _reject_non_finite(value)
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _reject_non_finite(value: Any) -> None:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError(f"cannot hash a non-finite number: {value!r}")
    if isinstance(value, Mapping):
        for key, item in value.items():
            if not isinstance(key, str):
                raise TypeError(f"JSON object keys must be strings, got {type(key).__name__}: {key!r}")
            _reject_non_finite(item)
    elif isinstance(value, list | tuple):
        for item in value:
            _reject_non_finite(item)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def sha256_json(value: Any) -> str:
    return sha256_text(canonical_json(value))


def sha256_file(path: str | Path, chunk_size: int = 1 << 20) -> str:
    """SHA-256 of a file's bytes, read in chunks (PDFs can be hundreds of MB)."""
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while block := handle.read(chunk_size):
            digest.update(block)
    return digest.hexdigest()


def sha256_source(path: str | Path) -> str:
    """SHA-256 of a source file with line endings normalized to \\n.

    Git on Windows checks files out with CRLF, so without normalizing, the same code would hash differently on
    two machines and every recipe fingerprint would differ between developers.
    """
    data = Path(path).read_bytes()
    return sha256_bytes(data.replace(b"\r\n", b"\n"))


def is_sha256(value: str) -> bool:
    return isinstance(value, str) and len(value) == 64 and set(value) <= _HEX


# --------------------------------------------------------------------------- IDs


def _uuid5(name: str) -> str:
    return str(uuid.uuid5(NAMESPACE, name))


def _check_type(artifact_type: str) -> None:
    if artifact_type not in ARTIFACT_TYPES:
        raise ValueError(f"unknown artifact type {artifact_type!r}; expected one of {', '.join(ARTIFACT_TYPES)}")


def content_hash(artifact_type: str, parents: Mapping[str, Any], content: Mapping[str, Any]) -> str:
    """sha256 of {"type", "parents", "content"} in canonical JSON. Parent IDs are part of the hash, so lineage
    is part of identity: the same chunks built from a different parse are a different chunk set."""
    _check_type(artifact_type)
    return sha256_json({"type": artifact_type, "parents": dict(parents), "content": dict(content)})


def artifact_id(artifact_type: str, content_hash_: str) -> str:
    """UUIDv5 of type + content hash: a real UUID, computed rather than random."""
    _check_type(artifact_type)
    if not is_sha256(content_hash_):
        raise ValueError(f"content hash must be 64 lowercase hex characters, got {content_hash_!r}")
    return _uuid5(f"{artifact_type}:{content_hash_}")


def document_id(slug: str) -> str:
    return _uuid5(f"document:{slug}")


def chunk_id(chunk_set_id: str, document_version_id: str, chunk_index: int) -> str:
    return _uuid5(f"chunk:{chunk_set_id}:{document_version_id}:{chunk_index}")


def question_id(eval_set_id: str, qid: str) -> str:
    return _uuid5(f"eval_question:{eval_set_id}:{qid}")


def revision_id(experiment_id: str, lock_hash: str) -> str:
    return _uuid5(f"revision:{experiment_id}:{lock_hash}")


def new_event_id() -> str:
    """Random UUIDv4 for events (experiments, evaluation runs, builds): they are not content."""
    return str(uuid.uuid4())


# --------------------------------------------------------------------------- recipe fingerprints


def source_hashes(modules: Iterable[str], package_root: Path = PACKAGE_ROOT) -> dict[str, str]:
    """{"medrag/ingestion/cleaning.py": sha256, ...} for the source files that implement a step.

    Paths are given relative to the package's parent ("medrag/..."), so they are the same on every machine.
    """
    hashes = {}
    for module in modules:
        relative = Path(module)
        if relative.is_absolute() or relative.parts[:1] != ("medrag",) or ".." in relative.parts:
            raise ValueError(f"source paths must look like 'medrag/<...>.py', got {module!r}")
        path = package_root.parent / relative
        if not path.is_file():
            raise FileNotFoundError(f"source file of a build step not found: {module}")
        hashes[relative.as_posix()] = sha256_source(path)
    return hashes


def recipe_fingerprint(
    step: str,
    step_version: int,
    params: Mapping[str, Any],
    parents: Mapping[str, Any],
    code: Mapping[str, str],
    libraries: Mapping[str, str],
) -> str:
    """The build cache key and the staleness check (data-model §3.4).

    `params` must already have defaults filled in, so writing a default out explicitly gives the same fingerprint
    as leaving it out. `code` comes from source_hashes(), `libraries` from provenance.library_versions().
    """
    return sha256_json(
        {
            "step": step,
            "step_version": step_version,
            "params": dict(params),
            "parents": dict(parents),
            "code": dict(code),
            "libraries": dict(libraries),
        }
    )

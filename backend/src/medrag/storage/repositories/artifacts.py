"""Artifacts in common: the `artifacts` registry, builds (recipe, fingerprint, provenance), files, and lineage.

Per-type rows (parses, chunk sets, ...) are written by the type's own repository; this one handles what every
artifact has. Methods do not open transactions: the caller wraps a whole operation in
`medrag.storage.database.transaction`, so an artifact and its rows are written together or not at all.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from typing import Any

from medrag.artifacts.identity import ARTIFACT_TYPES, artifact_id, canonical_json, is_sha256, new_event_id
from medrag.storage.database import utc_now
from medrag.storage.files import StoredFile


class ArtifactConflictError(RuntimeError):
    """The same key already holds different data. With content-derived IDs this means corruption or a bug."""


@dataclass(frozen=True)
class Artifact:
    id: str
    type: str
    content_hash: str


@dataclass(frozen=True)
class Build:
    id: str
    artifact_id: str
    recipe: dict[str, Any]
    recipe_fingerprint: str
    provenance: dict[str, Any]
    created_at: str
    created_by: str


_LINEAGE_SQL = """
WITH RECURSIVE walk(id, depth) AS (
    SELECT ?, 0
    UNION
    SELECT e.{next}, walk.depth + 1 FROM artifact_edges e JOIN walk ON e.{this} = walk.id
)
SELECT a.id, a.type, a.content_hash, min(walk.depth) AS depth
FROM walk JOIN artifacts a ON a.id = walk.id
WHERE walk.depth > 0
GROUP BY a.id
ORDER BY depth, a.type, a.id
"""


class ArtifactRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ------------------------------------------------------------------ registry

    def get(self, id_: str) -> Artifact | None:
        row = self.conn.execute("SELECT id, type, content_hash FROM artifacts WHERE id = ?", (id_,)).fetchone()
        return Artifact(*row) if row else None

    def register(self, artifact_type: str, content_hash: str) -> tuple[Artifact, bool]:
        """Insert the artifact if it is new. Returns (artifact, created). Registering existing content is a no-op:
        the ID is computed from the content, so the same content always lands on the same row."""
        artifact = Artifact(artifact_id(artifact_type, content_hash), artifact_type, content_hash)
        existing = self.get(artifact.id)
        if existing is not None:
            if existing != artifact:
                raise ArtifactConflictError(f"artifact {artifact.id} exists with different type or hash: {existing}")
            return existing, False
        self.conn.execute(
            "INSERT INTO artifacts (id, type, content_hash) VALUES (?, ?, ?)",
            (artifact.id, artifact.type, artifact.content_hash),
        )
        return artifact, True

    def counts_by_type(self) -> dict[str, int]:
        counts = dict.fromkeys(ARTIFACT_TYPES, 0)
        for artifact_type, count in self.conn.execute("SELECT type, count(*) FROM artifacts GROUP BY type"):
            counts[artifact_type] = count
        return counts

    # ------------------------------------------------------------------ builds

    def add_build(
        self,
        artifact_id_: str,
        recipe: dict[str, Any],
        recipe_fingerprint: str,
        provenance: dict[str, Any],
        created_by: str,
    ) -> Build:
        """Record one production of an artifact. A second build of the same artifact adds a row (evidence that it
        is reproducible)."""
        if not is_sha256(recipe_fingerprint):
            raise ValueError(f"recipe fingerprint must be a sha256 hex digest, got {recipe_fingerprint!r}")
        build = Build(new_event_id(), artifact_id_, recipe, recipe_fingerprint, provenance, utc_now(), created_by)
        self.conn.execute(
            "INSERT INTO artifact_builds (id, artifact_id, recipe, recipe_fingerprint, provenance, created_at, "
            "created_by) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                build.id,
                build.artifact_id,
                canonical_json(recipe),
                recipe_fingerprint,
                canonical_json(provenance),
                build.created_at,
                build.created_by,
            ),
        )
        return build

    def builds(self, artifact_id_: str) -> list[Build]:
        rows = self.conn.execute(
            "SELECT id, artifact_id, recipe, recipe_fingerprint, provenance, created_at, created_by "
            "FROM artifact_builds WHERE artifact_id = ? ORDER BY created_at, id",
            (artifact_id_,),
        )
        return [
            Build(r["id"], r["artifact_id"], json.loads(r["recipe"]), r["recipe_fingerprint"],
                  json.loads(r["provenance"]), r["created_at"], r["created_by"])
            for r in rows
        ]

    def find_by_fingerprint(self, recipe_fingerprint: str, artifact_type: str | None = None) -> list[Artifact]:
        """Artifacts built from this exact recipe: the build cache lookup (data-model §3.4)."""
        sql = (
            "SELECT DISTINCT a.id, a.type, a.content_hash "
            "FROM artifact_builds b JOIN artifacts a ON a.id = b.artifact_id WHERE b.recipe_fingerprint = ?"
        )
        params: list[Any] = [recipe_fingerprint]
        if artifact_type is not None:
            sql += " AND a.type = ?"
            params.append(artifact_type)
        return [Artifact(*row) for row in self.conn.execute(sql + " ORDER BY a.id", params)]

    # ------------------------------------------------------------------ files

    def add_file(self, artifact_id_: str, name: str, stored: StoredFile) -> None:
        """Record a file of an artifact. Recording the same file again is a no-op; a different file under the same
        name is a conflict."""
        existing = self.file(artifact_id_, name)
        if existing is not None:
            if existing != stored:
                raise ArtifactConflictError(f"artifact {artifact_id_} already has a different '{name}' file")
            return
        self.conn.execute(
            "INSERT INTO artifact_files (artifact_id, name, path, sha256, bytes) VALUES (?, ?, ?, ?, ?)",
            (artifact_id_, name, stored.path, stored.sha256, stored.bytes),
        )

    def file(self, artifact_id_: str, name: str) -> StoredFile | None:
        row = self.conn.execute(
            "SELECT path, sha256, bytes FROM artifact_files WHERE artifact_id = ? AND name = ?", (artifact_id_, name)
        ).fetchone()
        return StoredFile(*row) if row else None

    def files(self, artifact_id_: str | None = None) -> list[tuple[str, str, StoredFile]]:
        """(artifact id, file name, stored file) for one artifact, or for all artifacts."""
        sql = "SELECT artifact_id, name, path, sha256, bytes FROM artifact_files"
        params: tuple[str, ...] = ()
        if artifact_id_ is not None:
            sql += " WHERE artifact_id = ?"
            params = (artifact_id_,)
        rows = self.conn.execute(sql + " ORDER BY artifact_id, name", params)
        return [(r[0], r[1], StoredFile(r[2], r[3], r[4])) for r in rows]

    # ------------------------------------------------------------------ lineage

    def ancestors(self, artifact_id_: str) -> list[tuple[Artifact, int]]:
        """Every artifact this one was built from, directly or indirectly, with its distance (1 = parent)."""
        return self._walk(artifact_id_, this="child_id", next_="parent_id")

    def descendants(self, artifact_id_: str) -> list[tuple[Artifact, int]]:
        """Every artifact built from this one, directly or indirectly: what an upstream change affects."""
        return self._walk(artifact_id_, this="parent_id", next_="child_id")

    def _walk(self, artifact_id_: str, this: str, next_: str) -> list[tuple[Artifact, int]]:
        rows = self.conn.execute(_LINEAGE_SQL.format(this=this, next=next_), (artifact_id_,))
        return [(Artifact(r["id"], r["type"], r["content_hash"]), r["depth"]) for r in rows]

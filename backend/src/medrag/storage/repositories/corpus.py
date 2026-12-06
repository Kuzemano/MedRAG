"""The corpus: logical books (`documents`) and exact PDF files (`document_versions`).

Methods do not open transactions; the caller wraps an operation in `medrag.storage.database.transaction`.
"""

from __future__ import annotations

import re
import sqlite3
from dataclasses import dataclass

from medrag.artifacts.identity import document_id

SLUG_PATTERN = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")


def validate_slug(slug: str) -> str:
    if not SLUG_PATTERN.fullmatch(slug):
        raise ValueError(
            f"invalid book slug {slug!r}: use lowercase letters, digits, '-' and '_', starting with a letter or "
            "digit, at most 64 characters (e.g. 'pato-1')"
        )
    return slug


@dataclass(frozen=True)
class Document:
    id: str
    slug: str
    title: str | None
    language: str
    created_at: str
    created_by: str


@dataclass(frozen=True)
class DocumentVersion:
    id: str
    document_id: str
    sha256: str
    bytes: int
    n_pages: int


_DOCUMENT_COLUMNS = "id, slug, title, language, created_at, created_by"
_VERSION_COLUMNS = "id, document_id, sha256, bytes, n_pages"


class CorpusRepository:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn

    # ------------------------------------------------------------------ documents

    def get_document(self, slug: str) -> Document | None:
        row = self.conn.execute(f"SELECT {_DOCUMENT_COLUMNS} FROM documents WHERE slug = ?", (slug,)).fetchone()
        return Document(*row) if row else None

    def get_document_by_id(self, id_: str) -> Document | None:
        row = self.conn.execute(f"SELECT {_DOCUMENT_COLUMNS} FROM documents WHERE id = ?", (id_,)).fetchone()
        return Document(*row) if row else None

    def list_documents(self) -> list[Document]:
        return [Document(*r) for r in self.conn.execute(f"SELECT {_DOCUMENT_COLUMNS} FROM documents ORDER BY slug")]

    def add_document(
        self, slug: str, *, title: str | None, language: str, created_by: str, created_at: str
    ) -> Document:
        """Insert a new book. Its ID comes from the slug, so the same slug is the same book on every machine."""
        document = Document(document_id(validate_slug(slug)), slug, title, language, created_at, created_by)
        self.conn.execute(
            f"INSERT INTO documents ({_DOCUMENT_COLUMNS}) VALUES (?, ?, ?, ?, ?, ?)",
            (document.id, document.slug, document.title, document.language, document.created_at,
             document.created_by),
        )
        return document

    def set_title(self, slug: str, title: str | None) -> None:
        """The title is the one editable property of a book (its ID and slug are not: see the triggers)."""
        self.conn.execute("UPDATE documents SET title = ? WHERE slug = ?", (title, slug))

    # ------------------------------------------------------------------ versions

    def get_version(self, id_: str) -> DocumentVersion | None:
        row = self.conn.execute(f"SELECT {_VERSION_COLUMNS} FROM document_versions WHERE id = ?", (id_,)).fetchone()
        return DocumentVersion(*row) if row else None

    def find_version_by_sha256(self, sha256: str) -> DocumentVersion | None:
        row = self.conn.execute(
            f"SELECT {_VERSION_COLUMNS} FROM document_versions WHERE sha256 = ?", (sha256,)
        ).fetchone()
        return DocumentVersion(*row) if row else None

    def list_versions(self, document_id_: str | None = None) -> list[DocumentVersion]:
        sql = f"SELECT {_VERSION_COLUMNS} FROM document_versions"
        params: tuple[str, ...] = ()
        if document_id_ is not None:
            sql += " WHERE document_id = ?"
            params = (document_id_,)
        return [DocumentVersion(*r) for r in self.conn.execute(sql + " ORDER BY document_id, id", params)]

    def add_version(self, version: DocumentVersion) -> None:
        """Insert the per-type row of a document_version artifact (the `artifacts` row must already exist)."""
        self.conn.execute(
            f"INSERT INTO document_versions ({_VERSION_COLUMNS}) VALUES (?, ?, ?, ?, ?)",
            (version.id, version.document_id, version.sha256, version.bytes, version.n_pages),
        )

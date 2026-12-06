"""Importing PDFs: one exact PDF file becomes a `document_version` artifact of a book (`documents`).

`medrag import-pdf data/pdfs/pato-1.pdf` registers the book `pato-1` (if new) and the file's version. Its
identity is the SHA-256 of the PDF bytes, so:

- importing the same file again is a no-op;
- the same file under a different book slug is refused (the one conflict a human can create, data-model §1);
- a different file under an existing slug becomes a new version of that book (a new scan or edition).

PDFs are found on disk by hash, not by name (data-model §12), and live in data/pdfs/. A PDF imported from
somewhere else is copied there first, so later commands (parsing, Phase 4) can find it.
"""

from __future__ import annotations

import re
import shutil
import sqlite3
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

from medrag.artifacts.identity import artifact_id, content_hash, recipe_fingerprint, sha256_file
from medrag.artifacts.provenance import collect_provenance
from medrag.config import Settings
from medrag.storage.database import transaction, utc_now
from medrag.storage.repositories import ArtifactRepository, CorpusRepository, Document, DocumentVersion, validate_slug

IMPORT_STEP = "import_pdf"
IMPORT_STEP_VERSION = 1


class PdfImportError(ValueError):
    """The PDF cannot be imported as asked; the message says why and what to do."""


@dataclass(frozen=True)
class ImportResult:
    document: Document
    version: DocumentVersion
    imported: bool  # False: this exact file was already imported (nothing changed)
    document_created: bool
    pdf_path: Path  # where the file lives in data/pdfs/
    copied: bool  # the file was copied into data/pdfs/


def default_slug(path: Path) -> str:
    """pato-1.pdf -> pato-1; 'Full Book.pdf' -> full-book. The caller validates the result."""
    return re.sub(r"\s+", "-", path.stem.strip().lower())


def count_pages(path: Path) -> int:
    import pypdfium2 as pdfium  # imported lazily: only import-pdf needs it

    try:
        pdf = pdfium.PdfDocument(path)
    except pdfium.PdfiumError as error:
        raise PdfImportError(f"{path.name} is not a readable PDF: {error}") from error
    try:
        return len(pdf)
    finally:
        pdf.close()


def locate_pdf(pdf_dir: Path, sha256: str, size: int) -> Path | None:
    """The file in pdf_dir (recursively) with this content, if any. Sizes are compared first, so only files of
    the right size are hashed."""
    if not pdf_dir.is_dir():
        return None
    for candidate in sorted(pdf_dir.rglob("*")):
        if candidate.suffix.lower() == ".pdf" and candidate.is_file() and candidate.stat().st_size == size:
            if sha256_file(candidate) == sha256:
                return candidate
    return None


def _place_in_pdf_dir(source: Path, sha256: str, size: int, pdf_dir: Path) -> tuple[Path, bool]:
    """Make sure data/pdfs/ holds this file. Returns (its path there, whether it was copied). Never overwrites."""
    if source.is_relative_to(pdf_dir):
        return source, False
    existing = locate_pdf(pdf_dir, sha256, size)
    if existing is not None:
        return existing, False
    target = pdf_dir / source.name
    if target.exists():
        raise PdfImportError(
            f"{target} already exists and is a different file. Rename the PDF you are importing, or move the "
            "existing one; existing files are never overwritten."
        )
    pdf_dir.mkdir(parents=True, exist_ok=True)
    temporary = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
    try:
        shutil.copyfile(source, temporary)
        if sha256_file(temporary) != sha256:
            raise PdfImportError(f"copying {source} to {pdf_dir} produced a different file; nothing was imported")
        temporary.rename(target)
    finally:
        temporary.unlink(missing_ok=True)
    return target, True


def import_pdf(
    conn: sqlite3.Connection,
    settings: Settings,
    source: Path,
    *,
    slug: str | None = None,
    title: str | None = None,
    language: str = "mk",
) -> ImportResult:
    """Register `source` as a version of the book `slug` (default: from the file name) in the open database."""
    started = time.perf_counter()
    developer = settings.require_developer()
    source = Path(source).expanduser().resolve()
    if not source.is_file():
        raise PdfImportError(f"{source} does not exist or is not a file")
    with open(source, "rb") as handle:
        if handle.read(5) != b"%PDF-":
            raise PdfImportError(f"{source.name} is not a PDF file (it does not start with %PDF-)")
    slug = slug or default_slug(source)
    try:
        validate_slug(slug)
    except ValueError as error:
        raise PdfImportError(f"{error}. Pass --slug to choose one.") from error

    sha256 = sha256_file(source)
    size = source.stat().st_size
    corpus = CorpusRepository(conn)
    artifacts = ArtifactRepository(conn)

    _refuse_other_slug(corpus, sha256, slug)  # before copying anything
    n_pages = count_pages(source)
    pdf_path, copied = _place_in_pdf_dir(source, sha256, size, settings.pdf_dir.resolve())

    with transaction(conn):
        _refuse_other_slug(corpus, sha256, slug)  # again inside the transaction: the database may have changed
        document = corpus.get_document(slug)
        document_created = document is None
        if document is None:
            document = corpus.add_document(
                slug, title=title, language=language, created_by=developer, created_at=utc_now()
            )
        elif title is not None and title != document.title:
            corpus.set_title(slug, title)
            document = corpus.get_document(slug)

        existing = corpus.find_version_by_sha256(sha256)
        if existing is not None:
            return ImportResult(document, existing, False, document_created, pdf_path, copied)

        hash_ = content_hash("document_version", parents={}, content={"pdf_sha256": sha256})
        version = DocumentVersion(artifact_id("document_version", hash_), document.id, sha256, size, n_pages)
        artifacts.register("document_version", hash_)
        corpus.add_version(version)
        params = {"pdf_sha256": sha256}
        artifacts.add_build(
            version.id,
            recipe={
                "step": IMPORT_STEP,
                "step_version": IMPORT_STEP_VERSION,
                "params": params,
                # how it was imported (not part of the artifact's identity)
                "source": {"file_name": source.name, "slug": slug},
            },
            recipe_fingerprint=recipe_fingerprint(IMPORT_STEP, IMPORT_STEP_VERSION, params, {}, {}, {}),
            provenance=collect_provenance(extra={"duration_s": round(time.perf_counter() - started, 3)}),
            created_by=developer,
        )
    return ImportResult(document, version, True, document_created, pdf_path, copied)


def _refuse_other_slug(corpus: CorpusRepository, sha256: str, slug: str) -> None:
    existing = corpus.find_version_by_sha256(sha256)
    if existing is None:
        return
    owner = corpus.get_document_by_id(existing.document_id)
    if owner is not None and owner.slug != slug:
        raise PdfImportError(
            f"this exact PDF is already imported as book '{owner.slug}' (version {existing.id}). "
            f"A file belongs to one book; import it as '{owner.slug}' or not at all."
        )

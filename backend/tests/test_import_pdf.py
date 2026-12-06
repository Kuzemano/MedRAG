"""`medrag import-pdf`: PDFs become document versions of books; identity by content, never by file name."""

import shutil

import pytest

from medrag.artifacts import documents
from medrag.artifacts.documents import PdfImportError, default_slug, import_pdf, locate_pdf
from medrag.artifacts.identity import artifact_id, content_hash, document_id, sha256_file
from medrag.config import ConfigError, load_settings
from medrag.storage.repositories import ArtifactRepository, CorpusRepository


def counts(conn):
    tables = ("documents", "document_versions", "artifacts", "artifact_builds")
    return {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0] for t in tables}


def test_import_registers_book_version_artifact_and_build(workspace, initialized, make_pdf):
    pdf = make_pdf("pato-1.pdf", pages=3)
    result = import_pdf(workspace, initialized, pdf, title="Патологија 1")

    sha = sha256_file(pdf)
    expected_id = artifact_id("document_version", content_hash("document_version", {}, {"pdf_sha256": sha}))
    assert result.imported and result.document_created
    assert result.document.id == document_id("pato-1") and result.document.slug == "pato-1"
    assert result.document.title == "Патологија 1" and result.document.created_by == "tester"
    assert (result.version.id, result.version.sha256, result.version.n_pages) == (expected_id, sha, 3)
    assert result.version.bytes == pdf.stat().st_size

    artifacts = ArtifactRepository(workspace)
    assert artifacts.get(expected_id).type == "document_version"
    [build] = artifacts.builds(expected_id)
    assert build.created_by == "tester"
    assert build.recipe["source"] == {"file_name": "pato-1.pdf", "slug": "pato-1"}
    assert {"git_commit", "git_dirty", "libraries", "duration_s"} <= set(build.provenance)
    assert counts(workspace) == {"documents": 1, "document_versions": 1, "artifacts": 1, "artifact_builds": 1}


def test_a_pdf_from_elsewhere_is_copied_into_data_pdfs(workspace, initialized, make_pdf):
    pdf = make_pdf("pato-1.pdf")
    result = import_pdf(workspace, initialized, pdf)
    assert result.copied
    assert result.pdf_path == initialized.pdf_dir / "pato-1.pdf"
    assert sha256_file(result.pdf_path) == sha256_file(pdf)


def test_a_pdf_already_in_data_pdfs_is_not_copied(workspace, initialized, make_pdf):
    pdf = make_pdf("pato-1.pdf", directory=initialized.pdf_dir)
    result = import_pdf(workspace, initialized, pdf)
    assert not result.copied and result.pdf_path == pdf
    assert [p.name for p in initialized.pdf_dir.iterdir()] == ["pato-1.pdf"]


def test_reimporting_the_same_file_is_a_no_op(workspace, initialized, make_pdf):
    pdf = make_pdf("pato-1.pdf")
    first = import_pdf(workspace, initialized, pdf)
    before = counts(workspace)
    again = import_pdf(workspace, initialized, pdf)
    assert not again.imported and not again.document_created and not again.copied
    assert again.version == first.version
    assert counts(workspace) == before


def test_same_pdf_under_another_name_is_found_by_content(workspace, initialized, make_pdf):
    original = make_pdf("pato-1.pdf")
    first = import_pdf(workspace, initialized, original)
    renamed = initialized.data_dir.parent / "elsewhere" / "copy of pato.pdf"
    renamed.parent.mkdir()
    shutil.copyfile(original, renamed)
    again = import_pdf(workspace, initialized, renamed, slug="pato-1")
    assert not again.imported and again.version == first.version
    assert again.pdf_path == initialized.pdf_dir / "pato-1.pdf"  # located by hash, not copied a second time


def test_same_pdf_under_another_slug_is_refused(workspace, initialized, make_pdf):
    pdf = make_pdf("pato-1.pdf")
    import_pdf(workspace, initialized, pdf)
    before = counts(workspace)
    with pytest.raises(PdfImportError, match="already imported as book 'pato-1'"):
        import_pdf(workspace, initialized, pdf, slug="pathology")
    assert counts(workspace) == before


def test_new_file_for_an_existing_book_is_a_new_version(workspace, initialized, make_pdf):
    first = import_pdf(workspace, initialized, make_pdf("pato-1.pdf", variant=0))
    second = import_pdf(workspace, initialized, make_pdf("pato-1-2nd-edition.pdf", variant=1), slug="pato-1")
    assert second.imported and not second.document_created
    assert second.version.id != first.version.id
    assert second.document.id == first.document.id
    assert len(CorpusRepository(workspace).list_versions(first.document.id)) == 2


def test_a_different_file_with_a_taken_name_is_never_overwritten(workspace, initialized, make_pdf):
    existing = make_pdf("pato-1.pdf", variant=0, directory=initialized.pdf_dir)
    original = existing.read_bytes()
    other = make_pdf("pato-1.pdf", variant=1)  # same name, different content, outside data/pdfs
    with pytest.raises(PdfImportError, match="never overwritten"):
        import_pdf(workspace, initialized, other)
    assert existing.read_bytes() == original
    assert counts(workspace)["document_versions"] == 0


def test_title_is_updated_only_when_given(workspace, initialized, make_pdf):
    pdf = make_pdf("pato-1.pdf")
    import_pdf(workspace, initialized, pdf, title="Old")
    assert import_pdf(workspace, initialized, pdf).document.title == "Old"
    assert import_pdf(workspace, initialized, pdf, title="New").document.title == "New"


@pytest.mark.parametrize(
    ("name", "content", "message"),
    [
        ("notes.pdf", b"plain text, not a PDF", "not a PDF file"),
        ("broken.pdf", b"%PDF-1.7\n garbage", "not a readable PDF"),
    ],
)
def test_invalid_files_are_rejected(workspace, initialized, tmp_path, name, content, message):
    path = tmp_path / name
    path.write_bytes(content)
    with pytest.raises(PdfImportError, match=message):
        import_pdf(workspace, initialized, path)
    assert counts(workspace)["documents"] == 0
    assert not initialized.pdf_dir.exists() or list(initialized.pdf_dir.iterdir()) == []


def test_missing_file_and_bad_slug(workspace, initialized, make_pdf, tmp_path):
    with pytest.raises(PdfImportError, match="does not exist"):
        import_pdf(workspace, initialized, tmp_path / "missing.pdf")
    with pytest.raises(PdfImportError, match="--slug"):
        import_pdf(workspace, initialized, make_pdf("Book (2nd ed).pdf"))
    with pytest.raises(PdfImportError, match="invalid book slug"):
        import_pdf(workspace, initialized, make_pdf("book.pdf"), slug="Has Spaces")


def test_developer_name_is_required(workspace, initialized, make_pdf, monkeypatch):
    monkeypatch.delenv("MEDRAG_DEVELOPER")
    with pytest.raises(ConfigError, match="MEDRAG_DEVELOPER"):
        import_pdf(workspace, load_settings(), make_pdf())
    assert counts(workspace)["documents"] == 0


def test_failure_inside_the_transaction_writes_nothing(workspace, initialized, make_pdf, monkeypatch):
    def broken(*args, **kwargs):
        raise RuntimeError("simulated failure after the version row was written")

    monkeypatch.setattr(documents, "collect_provenance", broken)
    with pytest.raises(RuntimeError, match="simulated"):
        import_pdf(workspace, initialized, make_pdf("pato-1.pdf"))
    assert counts(workspace) == {"documents": 0, "document_versions": 0, "artifacts": 0, "artifact_builds": 0}


def test_production_cannot_be_imported_into(production, initialized, make_pdf):
    import sqlite3

    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        import_pdf(production, initialized, make_pdf("pato-1.pdf"))


def test_two_developers_get_the_same_ids(tmp_path, make_pdf, monkeypatch):
    """The same PDF imported into two separate workspaces by two developers: same book ID, same version ID."""
    from contextlib import closing

    from medrag.storage.database import init_database, open_workspace

    pdf = make_pdf("pato-1.pdf", pages=2)
    ids = []
    for developer in ("dev1", "dev2"):
        monkeypatch.setenv("MEDRAG_DATA_DIR", str(tmp_path / developer))
        monkeypatch.setenv("MEDRAG_DEVELOPER", developer)
        settings = load_settings()
        init_database(settings.workspace_db, "workspace", developer)
        with closing(open_workspace(settings)) as conn:
            result = import_pdf(conn, settings, pdf)
        ids.append((result.document.id, result.version.id))
    assert ids[0] == ids[1]


def test_default_slug_and_locate_pdf(initialized, make_pdf):
    assert default_slug(make_pdf("Pato-1.PDF")) == "pato-1"
    assert default_slug(make_pdf("Full  Book.pdf")) == "full-book"
    pdf = make_pdf("x.pdf", directory=initialized.pdf_dir / "nested")
    assert locate_pdf(initialized.pdf_dir, sha256_file(pdf), pdf.stat().st_size) == pdf
    assert locate_pdf(initialized.pdf_dir, "0" * 64, pdf.stat().st_size) is None
    assert locate_pdf(initialized.data_dir / "nowhere", "0" * 64, 1) is None


def test_workspace_writes_do_not_affect_production(workspace, initialized, make_pdf):
    before = initialized.production_db.read_bytes()
    import_pdf(workspace, initialized, make_pdf("pato-1.pdf"))
    import_pdf(workspace, initialized, make_pdf("full.pdf", variant=1))
    assert initialized.production_db.read_bytes() == before


def test_reinitialization_keeps_existing_data(workspace, initialized, make_pdf):
    from medrag.storage.database import init_database

    result = import_pdf(workspace, initialized, make_pdf("pato-1.pdf"))
    workspace.close()
    before = initialized.workspace_db.read_bytes()
    assert not init_database(initialized.workspace_db, "workspace", "someone-else").created
    assert initialized.workspace_db.read_bytes() == before
    from contextlib import closing

    from medrag.storage.database import open_workspace

    with closing(open_workspace(initialized)) as conn:
        assert CorpusRepository(conn).get_version(result.version.id) == result.version

import sqlite3
from collections.abc import Callable, Iterator
from contextlib import closing
from pathlib import Path

import pytest

from medrag.config import Settings, load_settings
from medrag.storage.database import init_database, open_production, open_workspace


@pytest.fixture(autouse=True)
def isolated_environment(tmp_path, monkeypatch):
    """Point every test at a throwaway data directory, so no test can read or write the real data/."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    monkeypatch.setenv("MEDRAG_DATA_DIR", str(data_dir))
    monkeypatch.setenv("MEDRAG_DB", str(data_dir / "test.db"))
    monkeypatch.setenv("MEDRAG_DEVICE", "cpu")
    monkeypatch.setenv("MEDRAG_DEVELOPER", "tester")
    monkeypatch.delenv("MEDRAG_ENV", raising=False)
    return data_dir


@pytest.fixture
def settings(isolated_environment) -> Settings:
    return load_settings()


@pytest.fixture
def initialized(settings) -> Settings:
    """Both databases created from the migrations, in the temporary data directory."""
    init_database(settings.workspace_db, "workspace", "tester")
    init_database(settings.production_db, "production", "tester")
    return settings


@pytest.fixture
def workspace(initialized) -> Iterator[sqlite3.Connection]:
    with closing(open_workspace(initialized)) as conn:
        yield conn


@pytest.fixture
def production(initialized) -> Iterator[sqlite3.Connection]:
    with closing(open_production(initialized)) as conn:
        yield conn


@pytest.fixture
def make_pdf(tmp_path) -> Callable[..., Path]:
    """make_pdf(name, pages=1, variant=0): write a small, valid PDF. Different `variant`s give different bytes."""
    import pypdfium2 as pdfium

    def make(name: str = "book.pdf", pages: int = 1, variant: int = 0, directory: Path | None = None) -> Path:
        directory = directory or tmp_path / "incoming"
        directory.mkdir(parents=True, exist_ok=True)
        pdf = pdfium.PdfDocument.new()
        for _ in range(pages):
            pdf.new_page(200 + variant, 300)  # the page size makes the bytes differ
        path = directory / name
        pdf.save(path)
        pdf.close()
        return path

    return make

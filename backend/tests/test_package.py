"""The package is importable and its entry points run from any working directory (no sys.path hacks)."""

import importlib
import subprocess
import sys

import pytest

MODULES = [
    "medrag.config",
    "medrag.main",
    "medrag.ingestion.cleaning",
    "medrag.ingestion.parser",
    "medrag.embedding.encoder",
    "medrag.storage.db",
    "medrag.storage.database",
    "medrag.storage.files",
    "medrag.storage.repositories",
    "medrag.artifacts.identity",
    "medrag.artifacts.provenance",
    "medrag.artifacts.documents",
]


@pytest.mark.parametrize("module", MODULES)
def test_module_imports(module):
    importlib.import_module(module)


@pytest.mark.parametrize(
    ("args", "expected"),
    [
        (["-m", "medrag.main"], "MedRAG initialized successfully!"),
        (["-m", "medrag.embedding.encoder", "--help"], "usage:"),
    ],
)
def test_entry_points_run_outside_the_repo(tmp_path, args, expected):
    result = subprocess.run(
        [sys.executable, *args], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=300
    )
    assert result.returncode == 0, result.stderr
    assert expected in result.stdout


def test_main_reports_the_isolated_test_database(tmp_path, isolated_environment):
    result = subprocess.run(
        [sys.executable, "-m", "medrag.main"], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8"
    )
    assert str((isolated_environment / "test.db").resolve()) in result.stdout
    assert "Device: cpu -> cpu" in result.stdout

"""The `medrag` command: db init / status / migrate and import-pdf, run in-process against a temporary data dir."""

import subprocess
import sys

import pytest

from medrag.main import main


def run(capsys, *argv):
    code = main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_status_before_init(capsys, settings):
    code, out, _ = run(capsys, "db", "status")
    assert code == 0
    assert out.count("not created: run `medrag db init`") == 2
    assert not settings.workspace_db.exists()  # status never creates anything


def test_init_then_status(capsys, settings):
    code, out, _ = run(capsys, "db", "init")
    assert code == 0
    assert "created  workspace" in out and "created  production" in out
    code, out, _ = run(capsys, "db", "init")
    assert code == 0 and out.count("not modified") == 2

    code, out, _ = run(capsys, "db", "status")
    assert code == 0
    assert out.count("schema version 1, up to date") == 2
    assert "role:      workspace, created" in out and "by tester" in out


def test_init_needs_a_developer_name(capsys, settings, monkeypatch):
    monkeypatch.delenv("MEDRAG_DEVELOPER")
    code, _, err = run(capsys, "db", "init")
    assert code == 1 and "MEDRAG_DEVELOPER is not set" in err
    assert not settings.workspace_db.exists()


def test_invalid_developer_name(capsys, monkeypatch):
    monkeypatch.setenv("MEDRAG_DEVELOPER", "Marko K")
    code, _, err = run(capsys, "db", "status")
    assert code == 1 and "not a valid developer name" in err


def test_import_pdf_and_verify(capsys, settings, make_pdf):
    run(capsys, "db", "init")
    pdf = make_pdf("pato-1.pdf", pages=2)
    code, out, _ = run(capsys, "import-pdf", str(pdf), "--title", "Патологија 1")
    assert code == 0
    assert "imported: book 'pato-1' (new)" in out and "2 pages" in out

    code, out, _ = run(capsys, "import-pdf", str(pdf))
    assert code == 0 and "already imported (nothing changed)" in out

    code, out, _ = run(capsys, "db", "status", "--verify")
    assert code == 0
    assert "pato-1  Патологија 1: 1 version(s)" in out
    assert "PDF pdfs/pato-1.pdf" in out and "no problems found" in out

    (settings.pdf_dir / "pato-1.pdf").unlink()
    code, out, _ = run(capsys, "db", "status", "--verify")
    assert code == 1 and "PDF MISSING" in out


def test_import_before_init_is_a_clear_error(capsys, make_pdf):
    code, _, err = run(capsys, "import-pdf", str(make_pdf()))
    assert code == 1 and "medrag db init" in err


def test_import_refusal_is_reported(capsys, make_pdf):
    run(capsys, "db", "init")
    pdf = make_pdf("pato-1.pdf")
    run(capsys, "import-pdf", str(pdf))
    code, _, err = run(capsys, "import-pdf", str(pdf), "--slug", "other")
    assert code == 1 and err.startswith("error: this exact PDF is already imported")


def test_migrate_when_up_to_date(capsys, settings):
    run(capsys, "db", "init")
    code, out, _ = run(capsys, "db", "migrate")
    assert code == 0 and "workspace.db is up to date" in out
    code, out, _ = run(capsys, "db", "migrate", "--production")
    assert code == 0 and "production.db is up to date" in out
    assert not settings.backups_dir.exists()  # nothing to migrate, so no backup


def test_swapped_databases_are_reported_by_status(capsys, settings):
    run(capsys, "db", "init")
    workspace = settings.workspace_db.read_bytes()
    settings.workspace_db.write_bytes(settings.production_db.read_bytes())
    settings.production_db.write_bytes(workspace)
    code, out, _ = run(capsys, "db", "status")
    assert code == 1 and out.count("PROBLEM") == 2


def test_info_shows_the_databases(capsys):
    code, out, _ = run(capsys)
    assert code == 0
    assert "Workspace database:" in out and "not created" in out
    assert "MedRAG initialized successfully!" in out


@pytest.mark.parametrize("args", [["db", "--help"], ["import-pdf", "--help"]])
def test_help(args, capsys):
    with pytest.raises(SystemExit) as exit_info:
        main(args)
    assert exit_info.value.code == 0
    assert "usage: medrag" in capsys.readouterr().out


def test_installed_command_runs(tmp_path):
    """The `medrag` console script exists and works from outside the repo."""
    result = subprocess.run(
        [sys.executable, "-m", "medrag.main", "db", "status"],
        cwd=tmp_path, capture_output=True, text=True, encoding="utf-8", timeout=120,
    )
    assert result.returncode == 0, result.stderr
    assert "workspace.db" in result.stdout

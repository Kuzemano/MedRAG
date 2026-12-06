"""The two local databases: creation, roles, read-only production, migrations and backups (architecture §6.1)."""

import shutil
import sqlite3
from contextlib import closing

import pytest

from medrag.storage import database
from medrag.storage.database import (
    MIGRATIONS_DIR,
    MigrationError,
    NotInitializedError,
    RoleMismatchError,
    SchemaOutOfDateError,
    connect,
    describe_database,
    discover_migrations,
    init_database,
    migrate_database,
    open_database,
    open_production,
    open_workspace,
    split_sql,
    transaction,
)

EXPECTED_TABLES = {
    "db_meta", "schema_migrations", "documents", "artifacts", "artifact_builds", "artifact_files",
    "document_versions", "parses", "chunk_sets", "chunk_set_documents", "chunks", "embedding_sets",
    "embedding_rows", "sparse_indexes", "dense_indexes", "retrieval_configs", "rerank_configs", "eval_sets",
    "eval_questions", "experiments", "experiment_revisions", "experiment_stages", "eval_runs", "eval_metrics",
    "eval_results",
}  # fmt: skip


def names(conn, kind):
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = ?", (kind,))}


# --------------------------------------------------------------------------- isolation


def test_tests_use_a_temporary_data_directory(settings, isolated_environment):
    from medrag.config import REPO_ROOT

    assert settings.data_dir == isolated_environment.resolve()
    assert not settings.workspace_db.is_relative_to(REPO_ROOT)
    assert settings.workspace_db.parent == settings.production_db.parent == settings.data_dir
    assert settings.workspace_db != settings.production_db


def test_legacy_database_setting_cannot_point_at_the_new_databases(isolated_environment, monkeypatch):
    from medrag.config import ConfigError, load_settings

    for name in ("workspace.db", "production.db"):
        monkeypatch.setenv("MEDRAG_DB", str(isolated_environment / name))
        with pytest.raises(ConfigError, match="legacy pipeline only"):
            load_settings()


def test_paths_with_spaces_and_cyrillic(tmp_path, monkeypatch):
    """A teammate's data directory may contain spaces or non-ASCII characters (SQLite opens files by URI)."""
    from medrag.config import load_settings

    monkeypatch.setenv("MEDRAG_DATA_DIR", str(tmp_path / "my data" / "Марко %20 #1"))
    settings = load_settings()
    init_database(settings.workspace_db, "workspace", "tester")
    init_database(settings.production_db, "production", "tester")
    with closing(open_workspace(settings)) as conn:
        assert conn.execute("SELECT role FROM db_meta").fetchone()[0] == "workspace"
    with closing(open_production(settings)) as conn:
        assert conn.execute("SELECT role FROM db_meta").fetchone()[0] == "production"
    assert sorted(p.name for p in settings.data_dir.iterdir()) == ["production.db", "workspace.db"]


# --------------------------------------------------------------------------- init


def test_init_creates_both_databases_with_their_roles(initialized):
    with closing(open_workspace(initialized)) as conn:
        assert conn.execute("SELECT role, created_by FROM db_meta").fetchone()[:] == ("workspace", "tester")
        assert names(conn, "table") >= EXPECTED_TABLES
        assert len(names(conn, "trigger")) == 27
        assert "artifact_edges" in names(conn, "view")
        assert [tuple(r) for r in conn.execute("SELECT version, name FROM schema_migrations")] == [(1, "initial")]
    with closing(open_production(initialized)) as conn:
        assert conn.execute("SELECT role FROM db_meta").fetchone()[0] == "production"


def test_init_is_idempotent_and_never_modifies_an_existing_database(initialized):
    databases = {initialized.workspace_db: "workspace", initialized.production_db: "production"}
    before = {path: path.read_bytes() for path in databases}
    for path, role in databases.items():
        result = init_database(path, role, "someone-else")
        assert not result.created and not result.pending
    assert {p: p.read_bytes() for p in before} == before


def test_init_refuses_a_database_of_the_other_role(initialized):
    with pytest.raises(RoleMismatchError):
        init_database(initialized.production_db, "workspace", "tester")


def test_init_refuses_a_file_that_is_not_a_medrag_database(settings):
    with closing(sqlite3.connect(settings.workspace_db)) as conn:
        conn.execute("CREATE TABLE documents (id INTEGER PRIMARY KEY)")  # e.g. the legacy medrag.db
    before = settings.workspace_db.read_bytes()
    with pytest.raises(NotInitializedError, match="not a MedRAG database"):
        init_database(settings.workspace_db, "workspace", "tester")
    assert settings.workspace_db.read_bytes() == before


def test_failed_init_leaves_no_file_behind(settings, tmp_path):
    broken = tmp_path / "broken_migrations"
    broken.mkdir()
    (broken / "0001_initial.sql").write_text("CREATE TABLE db_meta (x INTEGER);\nTHIS IS NOT SQL;\n")
    with pytest.raises(MigrationError):
        init_database(settings.workspace_db, "workspace", "tester", migrations_dir=broken)
    assert not settings.workspace_db.exists()
    assert list(settings.data_dir.iterdir()) == []


def test_connections_enforce_foreign_keys(workspace, production):
    assert workspace.execute("PRAGMA foreign_keys").fetchone()[0] == 1
    assert production.execute("PRAGMA foreign_keys").fetchone()[0] == 1


# --------------------------------------------------------------------------- roles and read-only production


def test_open_before_init_is_a_clear_error(settings):
    with pytest.raises(NotInitializedError, match="medrag db init"):
        open_workspace(settings)
    with pytest.raises(NotInitializedError):
        open_production(settings)
    assert not settings.workspace_db.exists()  # opening never creates a file


def test_swapped_files_are_detected(initialized, tmp_path):
    """Copying production.db over workspace.db (or the reverse) is refused, never silently used."""
    workspace_copy = tmp_path / "workspace.copy"
    shutil.copyfile(initialized.workspace_db, workspace_copy)
    shutil.copyfile(initialized.production_db, initialized.workspace_db)
    shutil.copyfile(workspace_copy, initialized.production_db)
    with pytest.raises(RoleMismatchError, match="production database, but a workspace"):
        open_workspace(initialized)
    with pytest.raises(RoleMismatchError, match="workspace database, but a production"):
        open_production(initialized)


@pytest.mark.parametrize(
    "statement",
    [
        "INSERT INTO documents (id, slug, created_at, created_by) VALUES ('x', 'x', 'x', 'x')",
        "DELETE FROM db_meta",
        "CREATE TABLE sneaky (x)",
        "DROP TABLE documents",
        "PRAGMA user_version = 7",
    ],
)
def test_production_is_read_only(production, initialized, statement):
    before = initialized.production_db.read_bytes()
    with pytest.raises(sqlite3.OperationalError, match="readonly|read-only"):
        production.execute(statement)
    assert initialized.production_db.read_bytes() == before


def test_production_cannot_be_made_writable_through_its_connection(production):
    production.execute("PRAGMA query_only = OFF")  # even with this guard removed, mode=ro still refuses
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        production.execute("INSERT INTO documents (id, slug, created_at, created_by) VALUES ('x', 'x', 'x', 'x')")


def test_workspace_is_writable(workspace):
    with transaction(workspace):
        workspace.execute(
            "INSERT INTO documents (id, slug, created_at, created_by) VALUES ('d', 'book', '2026', 'tester')"
        )
    assert workspace.execute("SELECT slug FROM documents").fetchone()[0] == "book"


def test_transaction_rolls_back_on_error(workspace):
    with pytest.raises(RuntimeError), transaction(workspace):
        workspace.execute("INSERT INTO documents (id, slug, created_at, created_by) VALUES ('d', 'b', 't', 'x')")
        raise RuntimeError("boom")
    assert workspace.execute("SELECT count(*) FROM documents").fetchone()[0] == 0
    assert not workspace.in_transaction


def test_transactions_do_not_nest(workspace):
    with transaction(workspace), pytest.raises(database.DatabaseError, match="do not nest"):
        with transaction(workspace):
            pass


# --------------------------------------------------------------------------- migrations


def test_discovered_migrations():
    migrations = discover_migrations()
    assert [m.label for m in migrations] == ["0001_initial"]
    assert [f.name for f in migrations[0].files] == ["0001_initial.sql", "0001_initial.sqlite.sql"]


def test_checksum_ignores_line_endings(tmp_path):
    """A Windows checkout (CRLF) must not look like an edited migration."""
    crlf = tmp_path / "crlf"
    crlf.mkdir()
    for path in MIGRATIONS_DIR.glob("*.sql"):
        (crlf / path.name).write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert discover_migrations(crlf)[0].checksum == discover_migrations()[0].checksum


def copy_migrations(tmp_path):
    directory = tmp_path / "migrations"
    shutil.copytree(MIGRATIONS_DIR, directory, ignore=shutil.ignore_patterns("__pycache__"))
    return directory


def test_edited_migration_stops_every_open(initialized, tmp_path):
    migrations = copy_migrations(tmp_path)
    path = migrations / "0001_initial.sql"
    path.write_text(path.read_text(encoding="utf-8") + "\n-- an innocent-looking edit\n", encoding="utf-8")
    with pytest.raises(MigrationError, match="edited after it was applied"):
        open_database(initialized.workspace_db, "workspace", read_only=False, migrations_dir=migrations)


def test_database_newer_than_the_code_is_refused(initialized, tmp_path):
    empty = tmp_path / "no_migrations"
    empty.mkdir()
    with pytest.raises(MigrationError, match="newer than the code"):
        open_database(initialized.workspace_db, "workspace", read_only=False, migrations_dir=empty)


@pytest.mark.parametrize(
    ("files", "message"),
    [
        ({"0001_a.sql": "", "0003_c.sql": ""}, "without gaps"),
        ({"0001_a.sql": "", "1_b.sql": ""}, "must be named"),
        ({"0001_a.sql": "", "0002_b.sqlite.sql": ""}, "without a portable counterpart"),
        ({"0001_a.sql": "", "0001_b.sqlite.sql": ""}, "does not match"),
    ],
)
def test_malformed_migration_directories(tmp_path, files, message):
    for name, text in files.items():
        (tmp_path / name).write_text(text)
    with pytest.raises(MigrationError, match=message):
        discover_migrations(tmp_path)


def add_migration(directory, name, sql):
    (directory / name).write_text(sql, encoding="utf-8")


def test_pending_migration_blocks_open_until_migrated(initialized, tmp_path):
    migrations = copy_migrations(tmp_path)
    add_migration(migrations, "0002_notes.sql", "CREATE TABLE notes (id TEXT PRIMARY KEY, text TEXT NOT NULL);\n")
    with pytest.raises(SchemaOutOfDateError, match="medrag db migrate"):
        open_database(initialized.workspace_db, "workspace", read_only=False, migrations_dir=migrations)
    with pytest.raises(SchemaOutOfDateError, match="--production"):
        open_database(initialized.production_db, "production", read_only=True, migrations_dir=migrations)

    result = migrate_database(
        initialized.workspace_db, "workspace", initialized.backups_dir, migrations_dir=migrations
    )
    assert [m.label for m in result.applied] == ["0002_notes"]
    with closing(open_database(initialized.workspace_db, "workspace", read_only=False,
                               migrations_dir=migrations)) as conn:
        assert "notes" in names(conn, "table")
    # migrating the workspace never touches production
    with pytest.raises(SchemaOutOfDateError):
        open_database(initialized.production_db, "production", read_only=True, migrations_dir=migrations)
    # and migrating again is a no-op
    again = migrate_database(initialized.workspace_db, "workspace", initialized.backups_dir,
                             migrations_dir=migrations)
    assert again.applied == [] and again.backup is None


def test_migration_makes_a_backup_first(workspace, initialized, tmp_path):
    with transaction(workspace):
        workspace.execute("INSERT INTO documents (id, slug, created_at, created_by) VALUES ('d', 'b', 't', 'x')")
    workspace.close()
    migrations = copy_migrations(tmp_path)
    add_migration(migrations, "0002_notes.sql", "CREATE TABLE notes (id TEXT PRIMARY KEY);\n")

    result = migrate_database(initialized.workspace_db, "workspace", initialized.backups_dir,
                              migrations_dir=migrations)
    assert result.backup is not None and result.backup.parent == initialized.backups_dir
    assert result.backup.name.startswith("workspace-before-0002-")
    with closing(sqlite3.connect(result.backup)) as backup:
        assert backup.execute("SELECT slug FROM documents").fetchall() == [("b",)]  # the data
        assert backup.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 1  # the old schema
        assert "notes" not in names(backup, "table")


def test_failing_migration_is_rolled_back_completely(initialized, tmp_path):
    migrations = copy_migrations(tmp_path)
    add_migration(
        migrations,
        "0002_broken.sql",
        "CREATE TABLE half_done (id TEXT);\nINSERT INTO half_done VALUES ('x');\nCREATE TABLE half_done (id TEXT);\n",
    )
    with pytest.raises(MigrationError, match="0002_broken failed and was rolled back.*before migrating is in"):
        migrate_database(initialized.workspace_db, "workspace", initialized.backups_dir, migrations_dir=migrations)
    with closing(connect(initialized.workspace_db, read_only=True)) as conn:
        assert "half_done" not in names(conn, "table")
        assert conn.execute("SELECT max(version) FROM schema_migrations").fetchone()[0] == 1
    assert len(list(initialized.backups_dir.iterdir())) == 1  # the backup is kept


def test_production_is_migrated_only_when_asked(initialized, tmp_path):
    migrations = copy_migrations(tmp_path)
    add_migration(migrations, "0002_notes.sql", "CREATE TABLE notes (id TEXT PRIMARY KEY);\n")
    migrate_database(initialized.workspace_db, "workspace", initialized.backups_dir, migrations_dir=migrations)
    with pytest.raises(RoleMismatchError):  # the workspace command can't be pointed at production
        migrate_database(initialized.production_db, "workspace", initialized.backups_dir,
                         migrations_dir=migrations)
    result = migrate_database(initialized.production_db, "production", initialized.backups_dir,
                              migrations_dir=migrations)
    assert result.backup.name.startswith("production-before-0002-")
    open_database(initialized.production_db, "production", read_only=True, migrations_dir=migrations).close()


# --------------------------------------------------------------------------- SQL splitting and status


def test_split_sql_keeps_trigger_bodies_whole():
    script = """
    -- a comment; with a semicolon
    CREATE TABLE t (x TEXT);  -- trailing comment
    CREATE TRIGGER t_immutable BEFORE UPDATE ON t
    BEGIN SELECT RAISE(ABORT, 'it''s immutable; really'); END;
    -- comment at the end
    """
    statements = list(split_sql(script))
    assert len(statements) == 2
    assert statements[1].endswith("END;")


def test_split_sql_rejects_an_unterminated_statement():
    with pytest.raises(MigrationError, match="missing ';'"):
        list(split_sql("CREATE TABLE t (x TEXT);\nCREATE TABLE u (y TEXT)\n"))


def test_describe_database_reports_problems_instead_of_raising(initialized):
    assert describe_database(initialized.workspace_db, "workspace").error is None
    assert describe_database(initialized.workspace_db, "production").error.startswith(str(initialized.workspace_db))
    missing = describe_database(initialized.data_dir / "nope.db", "workspace")
    assert not missing.exists and missing.error is None

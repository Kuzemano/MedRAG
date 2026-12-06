"""The two local databases: workspace.db and production.db (architecture §6, data-model §9).

- `open_workspace()` opens workspace.db read-write; `open_production()` opens production.db read-only.
  Both check the file's role (db_meta) and that its schema is current, so the two files can never be swapped
  unnoticed, and SQLite itself refuses any write to production.db through an ordinary connection.
- `init_database()` creates a database from the migration files. An existing database is never modified by it.
- `migrate_database()` applies pending migrations, after backing the file up. It is the only function here that
  opens production.db for writing, and only `medrag db migrate --production` calls it for that file.

Migrations are `NNNN_name.sql` (portable SQL, shared with PostgreSQL in Phase 7) plus an optional
`NNNN_name.sqlite.sql` (SQLite-only). Each migration runs in one transaction and its checksum is recorded; an
applied migration whose file has since been edited stops every open with an error.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterator
from contextlib import closing, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from medrag.artifacts.identity import sha256_json, sha256_source
from medrag.config import Settings, load_settings

Role = Literal["workspace", "production"]
ROLES: tuple[Role, ...] = ("workspace", "production")

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

_PORTABLE = re.compile(r"(\d{4})_([a-z0-9_]+)\.sql")
_SQLITE_ONLY = re.compile(r"(\d{4})_([a-z0-9_]+)\.sqlite\.sql")

SCHEMA_MIGRATIONS_DDL = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     INTEGER PRIMARY KEY,
    name        TEXT NOT NULL,
    checksum    TEXT NOT NULL,
    applied_at  TEXT NOT NULL
)"""


# --------------------------------------------------------------------------- errors


class DatabaseError(RuntimeError):
    """Base class: every message says what is wrong and what to do about it."""


class NotInitializedError(DatabaseError):
    pass


class RoleMismatchError(DatabaseError):
    pass


class MigrationError(DatabaseError):
    pass


class SchemaOutOfDateError(DatabaseError):
    pass


# --------------------------------------------------------------------------- small helpers


def utc_now() -> str:
    """UTC timestamp in the stored form: 2026-12-06T10:00:00.000000Z."""
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    """One write transaction: committed if the block succeeds, rolled back if it raises. Not nestable."""
    if conn.in_transaction:
        raise DatabaseError("a transaction is already open on this connection (transactions do not nest)")
    conn.execute("BEGIN IMMEDIATE")  # take the write lock now, not halfway through
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def split_sql(script: str) -> Iterator[str]:
    """Split a SQL script into statements (trigger bodies with inner ';' stay whole).

    Statements are executed one by one inside the migration's transaction: sqlite3's executescript() would commit
    the open transaction first.
    """
    buffer: list[str] = []
    for line in script.splitlines():
        buffer.append(line)
        text = "\n".join(buffer)
        if sqlite3.complete_statement(text):
            if _strip_comments(text).strip(" \t\n;"):
                yield text.strip()
            buffer = []
    rest = _strip_comments("\n".join(buffer)).strip()
    if rest:
        raise MigrationError(f"incomplete SQL statement at the end of the script (missing ';'?): {rest[:80]!r}")


def _strip_comments(text: str) -> str:
    return "\n".join(line for line in text.splitlines() if not line.strip().startswith("--"))


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    row = conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (name,)).fetchone()
    return row is not None


# --------------------------------------------------------------------------- migrations


@dataclass(frozen=True)
class Migration:
    version: int
    name: str
    files: tuple[Path, ...]  # the portable file first, then the SQLite-only file if there is one
    checksum: str  # over the files' contents with line endings normalized (git may check out CRLF)

    @property
    def label(self) -> str:
        return f"{self.version:04d}_{self.name}"


def discover_migrations(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """The migrations in `directory`, in order. A stray or misnamed .sql file is an error, not silently skipped."""
    portable: dict[int, tuple[str, Path]] = {}
    sqlite_only: dict[int, tuple[str, Path]] = {}
    for path in sorted(directory.glob("*.sql")):
        if match := _SQLITE_ONLY.fullmatch(path.name):
            target = sqlite_only
        elif match := _PORTABLE.fullmatch(path.name):
            target = portable
        else:
            raise MigrationError(f"{path.name}: migration files must be named NNNN_name.sql or NNNN_name.sqlite.sql")
        version = int(match.group(1))
        if version in target:
            raise MigrationError(f"two migration files with version {version:04d} in {directory}")
        target[version] = (match.group(2), path)

    migrations = []
    for expected, version in enumerate(sorted(portable), start=1):
        if version != expected:
            raise MigrationError(f"migration versions must be 0001, 0002, ... without gaps; found {version:04d}")
        name, path = portable[version]
        files = [path]
        if version in sqlite_only:
            if sqlite_only[version][0] != name:
                raise MigrationError(f"{sqlite_only[version][1].name} does not match {path.name}")
            files.append(sqlite_only.pop(version)[1])
        checksum = sha256_json({f.name: sha256_source(f) for f in files})
        migrations.append(Migration(version, name, tuple(files), checksum))
    if sqlite_only:
        orphans = ", ".join(p.name for _, p in sqlite_only.values())
        raise MigrationError(f"SQLite-only migration files without a portable counterpart: {orphans}")
    return migrations


@dataclass(frozen=True)
class AppliedMigration:
    version: int
    name: str
    checksum: str
    applied_at: str


@dataclass(frozen=True)
class MigrationStatus:
    applied: list[AppliedMigration]
    pending: list[Migration]

    @property
    def version(self) -> int:
        return self.applied[-1].version if self.applied else 0


def applied_migrations(conn: sqlite3.Connection) -> list[AppliedMigration]:
    if not _table_exists(conn, "schema_migrations"):
        return []
    rows = conn.execute("SELECT version, name, checksum, applied_at FROM schema_migrations ORDER BY version")
    return [AppliedMigration(*row) for row in rows]


def migration_status(conn: sqlite3.Connection, migrations: list[Migration]) -> MigrationStatus:
    """Compare the database with the migration files. Raises if they disagree about the past."""
    applied = applied_migrations(conn)
    by_version = {m.version: m for m in migrations}
    for record in applied:
        migration = by_version.get(record.version)
        if migration is None:
            raise MigrationError(
                f"the database has migration {record.version:04d}_{record.name}, which this code does not know: "
                "the database is newer than the code. Update the code (git pull) before using it."
            )
        if migration.checksum != record.checksum or migration.name != record.name:
            raise MigrationError(
                f"migration {migration.label} was edited after it was applied to this database "
                f"(checksum {record.checksum[:12]} recorded, {migration.checksum[:12]} now). Applied migrations must "
                "never change: restore the file (git checkout) and put the change in a new migration."
            )
    done = {record.version for record in applied}
    return MigrationStatus(applied, [m for m in migrations if m.version not in done])


def _apply(conn: sqlite3.Connection, migration: Migration) -> None:
    """Apply one migration in one transaction: all of it, or nothing."""
    conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(SCHEMA_MIGRATIONS_DDL)
        for path in migration.files:
            for statement in split_sql(path.read_text(encoding="utf-8")):
                conn.execute(statement)
        conn.execute(
            "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
            (migration.version, migration.name, migration.checksum, utc_now()),
        )
    except BaseException as error:
        conn.execute("ROLLBACK")
        if isinstance(error, sqlite3.Error | MigrationError):
            raise MigrationError(f"migration {migration.label} failed and was rolled back: {error}") from error
        raise
    conn.execute("COMMIT")


def backup_database(conn: sqlite3.Connection, path: Path, backups_dir: Path, label: str) -> Path:
    """Copy the open database to backups_dir/<name>-<label>-<timestamp>.db with SQLite's backup API (consistent
    even while the file is open). Never overwrites an existing backup."""
    backups_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    target = backups_dir / f"{path.stem}-{label}-{stamp}.db"
    if target.exists():
        raise DatabaseError(f"backup file already exists, refusing to overwrite it: {target}")
    with closing(sqlite3.connect(target)) as destination:
        conn.backup(destination)
    return target


# --------------------------------------------------------------------------- connections


def connect(path: Path, *, read_only: bool) -> sqlite3.Connection:
    """Open an existing database file. Never creates one (that is init_database's job).

    Read-only connections use SQLite's `mode=ro` (the file cannot be written through them) plus `query_only`.
    Every connection enforces foreign keys and returns rows as sqlite3.Row. Autocommit: transactions only where
    `with transaction(conn)` says so.
    """
    path = Path(path).resolve()
    if not path.is_file():
        raise NotInitializedError(f"{path} does not exist. Create it with `medrag db init`.")
    uri = f"{path.as_uri()}?mode={'ro' if read_only else 'rw'}"
    conn = sqlite3.connect(uri, uri=True, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        if read_only:
            conn.execute("PRAGMA query_only = ON")
    except BaseException:
        conn.close()
        raise
    return conn


def read_role(conn: sqlite3.Connection, path: Path) -> sqlite3.Row:
    if not _table_exists(conn, "db_meta"):
        raise NotInitializedError(
            f"{path} is not a MedRAG database (it has no db_meta table). Refusing to use it; "
            "move it out of the data directory and run `medrag db init`."
        )
    row = conn.execute("SELECT role, created_at, created_by FROM db_meta").fetchone()
    if row is None:
        raise NotInitializedError(f"{path} has no db_meta row: its initialization did not finish.")
    return row


def check_role(conn: sqlite3.Connection, path: Path, expected: Role) -> None:
    role = read_role(conn, path)["role"]
    if role != expected:
        raise RoleMismatchError(
            f"{path} is a {role} database, but a {expected} database was expected here. "
            "The two files may have been swapped or copied over each other; nothing was changed."
        )


def open_database(
    path: Path, role: Role, *, read_only: bool, migrations_dir: Path = MIGRATIONS_DIR
) -> sqlite3.Connection:
    """Open `path`, check that it is a `role` database and that its schema matches the migration files."""
    conn = connect(path, read_only=read_only)
    try:
        check_role(conn, path, role)
        status = migration_status(conn, discover_migrations(migrations_dir))
        if status.pending:
            command = "medrag db migrate" + (" --production" if role == "production" else "")
            names = ", ".join(m.label for m in status.pending)
            raise SchemaOutOfDateError(f"{path} needs migrations {names}. Run `{command}` (it makes a backup first).")
    except BaseException:
        conn.close()
        raise
    return conn


def open_workspace(settings: Settings | None = None) -> sqlite3.Connection:
    """workspace.db, read-write: where all ordinary work happens."""
    settings = settings or load_settings()
    return open_database(settings.workspace_db, "workspace", read_only=False)


def open_production(settings: Settings | None = None) -> sqlite3.Connection:
    """production.db, read-only. There is deliberately no read-write variant for ordinary code."""
    settings = settings or load_settings()
    return open_database(settings.production_db, "production", read_only=True)


# --------------------------------------------------------------------------- init and migrate


@dataclass
class InitResult:
    path: Path
    role: Role
    created: bool
    applied: list[Migration] = field(default_factory=list)
    pending: list[Migration] = field(default_factory=list)  # for an existing database that needs `db migrate`


def init_database(
    path: Path, role: Role, created_by: str, *, migrations_dir: Path = MIGRATIONS_DIR
) -> InitResult:
    """Create a `role` database at `path` from the migrations. Idempotent: an existing database is only checked
    (opened read-only), never modified, and pending migrations are reported for `medrag db migrate`.

    The new database is built under a temporary name and renamed into place when complete, so an interrupted
    init never leaves a half-initialized file behind.
    """
    if role not in ROLES:
        raise ValueError(f"role must be one of {ROLES}, got {role!r}")
    path = Path(path).resolve()
    migrations = discover_migrations(migrations_dir)

    if path.exists():
        with closing(connect(path, read_only=True)) as conn:
            check_role(conn, path, role)
            status = migration_status(conn, migrations)
        return InitResult(path, role, created=False, pending=status.pending)

    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".init-tmp")
    temporary.unlink(missing_ok=True)  # left over from an interrupted init; never a real database
    try:
        conn = sqlite3.connect(f"{temporary.as_uri()}?mode=rwc", uri=True, isolation_level=None)
        with closing(conn):
            conn.execute("PRAGMA foreign_keys = ON")
            for migration in migrations:
                _apply(conn, migration)
            with transaction(conn):
                conn.execute(
                    "INSERT INTO db_meta (singleton, role, created_at, created_by) VALUES (1, ?, ?, ?)",
                    (role, utc_now(), created_by),
                )
        temporary.rename(path)  # fails (and keeps the existing file) if `path` appeared meanwhile, on Windows
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise
    return InitResult(path, role, created=True, applied=migrations)


@dataclass
class MigrateResult:
    path: Path
    applied: list[Migration]
    backup: Path | None


def migrate_database(
    path: Path,
    role: Role,
    backups_dir: Path,
    *,
    migrations_dir: Path = MIGRATIONS_DIR,
) -> MigrateResult:
    """Apply pending migrations to an existing `role` database, after backing it up. Each migration is one
    transaction; if one fails, it is rolled back, the earlier ones stay applied, and the backup is kept."""
    path = Path(path).resolve()
    migrations = discover_migrations(migrations_dir)
    with closing(connect(path, read_only=False)) as conn:
        check_role(conn, path, role)
        status = migration_status(conn, migrations)
        if not status.pending:
            return MigrateResult(path, [], None)
        backup = backup_database(conn, path, backups_dir, f"before-{status.pending[0].version:04d}")
        for migration in status.pending:
            try:
                _apply(conn, migration)
            except MigrationError as error:
                raise MigrationError(f"{error}. The database as it was before migrating is in {backup}") from error
    return MigrateResult(path, status.pending, backup)


# --------------------------------------------------------------------------- status


@dataclass
class DatabaseInfo:
    path: Path
    expected_role: Role
    exists: bool
    role: str | None = None
    created_at: str | None = None
    created_by: str | None = None
    status: MigrationStatus | None = None
    error: str | None = None  # why the database cannot be used, if it cannot


def describe_database(path: Path, role: Role, *, migrations_dir: Path = MIGRATIONS_DIR) -> DatabaseInfo:
    """What `medrag db status` shows about one database. Opens it read-only; never raises for a broken database,
    it reports the problem instead."""
    path = Path(path).resolve()
    info = DatabaseInfo(path, role, exists=path.is_file())
    if not info.exists:
        return info
    try:
        with closing(connect(path, read_only=True)) as conn:
            meta = read_role(conn, path)
            info.role, info.created_at, info.created_by = meta["role"], meta["created_at"], meta["created_by"]
            check_role(conn, path, role)
            info.status = migration_status(conn, discover_migrations(migrations_dir))
    except (DatabaseError, sqlite3.Error) as error:
        info.error = str(error)
    return info

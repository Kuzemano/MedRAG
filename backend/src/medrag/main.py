"""The `medrag` command (also `python -m medrag.main`).

    medrag                         show the settings and the state of the databases
    medrag db init                 create workspace.db and production.db (existing files are only checked)
    medrag db status [--verify]    roles, schema versions, contents; --verify re-hashes PDFs and artifact files
    medrag db migrate              apply pending migrations to workspace.db (backup first)
    medrag db migrate --production the same for production.db; the only command that writes production.db
    medrag import-pdf <file.pdf>   register a PDF as a version of a book (--slug, --title)

Phase 4 adds plan/run/show/list for experiments.
"""

from __future__ import annotations

import argparse
import sqlite3
import sys
from collections.abc import Sequence
from contextlib import closing
from pathlib import Path

from medrag.artifacts.documents import PdfImportError, import_pdf, locate_pdf
from medrag.config import ConfigError, Settings, load_settings, resolve_device
from medrag.storage.database import (
    DatabaseError,
    DatabaseInfo,
    connect,
    describe_database,
    init_database,
    migrate_database,
    open_workspace,
)
from medrag.storage.files import ArtifactFileStore, FileIntegrityError
from medrag.storage.repositories import ArtifactConflictError, ArtifactRepository, CorpusRepository

EXPECTED_ERRORS = (ConfigError, DatabaseError, PdfImportError, FileIntegrityError, ArtifactConflictError)


def main(argv: Sequence[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")  # Windows pipes default to cp1252, which has no Cyrillic
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        settings = load_settings()
        return args.handler(settings, args)
    except EXPECTED_ERRORS as error:
        print(f"error: {error}", file=sys.stderr)
        return 1


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="medrag", description="Experiment-driven RAG over medical textbooks.")
    parser.set_defaults(handler=cmd_info)
    commands = parser.add_subparsers(title="commands", metavar="<command>")

    db = commands.add_parser("db", help="create, inspect and migrate the local databases")
    db.set_defaults(handler=lambda settings, args: (db.print_help(), 0)[1])
    db_commands = db.add_subparsers(title="database commands", metavar="<db command>")
    init = db_commands.add_parser("init", help="create workspace.db and production.db if they do not exist")
    init.set_defaults(handler=cmd_db_init)
    status = db_commands.add_parser("status", help="show roles, schema versions and contents")
    status.add_argument("--verify", action="store_true", help="also re-hash the PDFs and every artifact file")
    status.set_defaults(handler=cmd_db_status)
    migrate = db_commands.add_parser("migrate", help="apply pending migrations (makes a backup first)")
    migrate.add_argument(
        "--production", action="store_true", help="migrate production.db instead of workspace.db (needs approval)"
    )
    migrate.set_defaults(handler=cmd_db_migrate)

    pdf = commands.add_parser("import-pdf", help="register a PDF as a version of a book in workspace.db")
    pdf.add_argument("pdf", type=Path, help="the PDF file; copied into data/pdfs/ if it is elsewhere")
    pdf.add_argument("--slug", help="the book's short name (default: from the file name, e.g. pato-1)")
    pdf.add_argument("--title", help="the book's title")
    pdf.add_argument("--language", default="mk", help="language code (default: mk)")
    pdf.set_defaults(handler=cmd_import_pdf)
    return parser


# --------------------------------------------------------------------------- commands


def cmd_info(settings: Settings, args: argparse.Namespace) -> int:
    print("================================")
    print("       Welcome to MedRAG")
    print("================================")
    print(f"Environment: {settings.environment}")
    print(f"Data directory: {settings.data_dir}")
    print(f"Developer: {settings.developer or '(MEDRAG_DEVELOPER not set)'}")
    print(f"Database: {settings.database_path}  (legacy pipeline)")
    for info in (describe_database(settings.workspace_db, "workspace"),
                 describe_database(settings.production_db, "production")):
        print(f"{info.expected_role.capitalize()} database: {info.path}  ({_short_state(info)})")
    print(f"Device: {settings.device} -> {resolve_device(settings.device)}")
    print("\nMedRAG initialized successfully!")
    return 0


def cmd_db_init(settings: Settings, args: argparse.Namespace) -> int:
    developer = settings.require_developer()
    for path, role in ((settings.workspace_db, "workspace"), (settings.production_db, "production")):
        result = init_database(path, role, developer)
        if result.created:
            versions = ", ".join(m.label for m in result.applied)
            print(f"created  {role:<10} {result.path}  (migrations {versions})")
        else:
            note = "up to date"
            if result.pending:
                command = "medrag db migrate" + (" --production" if role == "production" else "")
                note = f"needs migrations {', '.join(m.label for m in result.pending)}: run `{command}`"
            print(f"exists   {role:<10} {result.path}  ({note}; not modified)")
    settings.artifacts_dir.mkdir(parents=True, exist_ok=True)
    settings.pdf_dir.mkdir(parents=True, exist_ok=True)
    return 0


def cmd_db_status(settings: Settings, args: argparse.Namespace) -> int:
    print(f"Data directory: {settings.data_dir}")
    print(f"Developer:      {settings.developer or '(MEDRAG_DEVELOPER not set)'}")
    problems = 0
    for path, role in ((settings.workspace_db, "workspace"), (settings.production_db, "production")):
        info = describe_database(path, role)
        print(f"\n{path.name}  {path}")
        print(f"  state:     {_short_state(info)}")
        if info.error or not info.exists:
            problems += bool(info.error)
            continue
        print(f"  role:      {info.role}, created {info.created_at} by {info.created_by}")
        with closing(connect(path, read_only=True)) as conn:
            problems += _print_contents(conn, settings, verify=args.verify)
    if args.verify:
        print(f"\nverification: {'no problems found' if problems == 0 else f'{problems} problem(s)'}")
    return 1 if problems else 0


def cmd_db_migrate(settings: Settings, args: argparse.Namespace) -> int:
    path, role = (
        (settings.production_db, "production") if args.production else (settings.workspace_db, "workspace")
    )
    result = migrate_database(path, role, settings.backups_dir)
    if not result.applied:
        print(f"{path.name} is up to date; nothing to do.")
        return 0
    print(f"backup:  {result.backup}")
    for migration in result.applied:
        print(f"applied: {migration.label}")
    return 0


def cmd_import_pdf(settings: Settings, args: argparse.Namespace) -> int:
    with closing(open_workspace(settings)) as conn:
        result = import_pdf(conn, settings, args.pdf, slug=args.slug, title=args.title, language=args.language)
    version = result.version
    if result.copied:
        print(f"copied   {args.pdf} -> {result.pdf_path}")
    verb = "imported" if result.imported else "already imported (nothing changed)"
    book = f"book '{result.document.slug}'" + (" (new)" if result.document_created else "")
    print(f"{verb}: {book}")
    print(f"  document version {version.id}")
    print(f"  sha256 {version.sha256}, {version.n_pages} pages, {version.bytes:,} bytes")
    return 0


# --------------------------------------------------------------------------- helpers


def _short_state(info: DatabaseInfo) -> str:
    if not info.exists:
        return "not created: run `medrag db init`"
    if info.error:
        return f"PROBLEM: {info.error}"
    status = info.status
    if status is None:
        return "unknown"
    if status.pending:
        return f"schema version {status.version}, needs {', '.join(m.label for m in status.pending)}"
    return f"schema version {status.version}, up to date"


def _print_contents(conn: sqlite3.Connection, settings: Settings, *, verify: bool) -> int:
    """Print what a database holds. Returns the number of problems found by verification."""
    corpus, artifacts = CorpusRepository(conn), ArtifactRepository(conn)
    counts = {name: count for name, count in artifacts.counts_by_type().items() if count}
    experiments = conn.execute("SELECT count(*) FROM experiments").fetchone()[0]
    runs = conn.execute("SELECT count(*) FROM eval_runs").fetchone()[0]
    print(f"  artifacts: {', '.join(f'{k} {v}' for k, v in counts.items()) or 'none'}")
    print(f"  experiments: {experiments}, evaluation runs: {runs}")

    problems = 0
    documents = corpus.list_documents()
    if documents:
        print("  books:")
    for document in documents:
        versions = corpus.list_versions(document.id)
        title = f"  {document.title}" if document.title else ""
        print(f"    {document.slug}{title}: {len(versions)} version(s)")
        for version in versions:
            line = f"      {version.id}  {version.n_pages} pages  sha256 {version.sha256[:12]}"
            if verify:
                found = locate_pdf(settings.pdf_dir, version.sha256, version.bytes)
                if found is None:
                    problems += 1
                    line += "  PDF MISSING from data/pdfs/"
                else:
                    line += f"  PDF {found.relative_to(settings.data_dir).as_posix()}"
            print(line)

    if verify:
        store = ArtifactFileStore(settings.data_dir)
        files = artifacts.files()
        for artifact_id, name, stored in files:
            try:
                store.verify(stored)
            except FileIntegrityError as error:
                problems += 1
                print(f"  FILE PROBLEM ({artifact_id} {name}): {error}")
        print(f"  artifact files checked: {len(files)}")
    return problems


if __name__ == "__main__":
    sys.exit(main())

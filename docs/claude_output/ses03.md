Phase 3 is done: the two local databases now exist as working code. All 230 tests pass (the original 66 plus 164 new) and lint is clean. Your real data/ folder was not touched; nothing in it was created or changed. Nothing is committed.

To set up your databases, run this from backend/ (in PowerShell, use $env:MEDRAG_DEVELOPER = "dev1" for the first line):
export MEDRAG_DEVELOPER=dev1
uv run medrag db init
uv run medrag import-pdf ../data/pdfs/pato-1.pdf
uv run medrag import-pdf ../data/pdfs/full.pdf
uv run medrag db status --verify
I ran this whole sequence on a temporary copy, and importing pato-1.pdf worked (105 pages).

How production and workspace are kept apart:
- Production can't be written by ordinary work. It is opened read-only, with a second guard on top. A test turns that second guard off and writes are still refused. The only command that writes production.db is medrag db migrate --production.
- The two files can't be mixed up. Each database records its role, and this is checked every time it is opened. If someone copies one file over the other, every command stops with an error.
- db init never changes an existing database. You can re-run it safely. A database is created under a temporary name and only appears once it is complete.
- Schema changes are guarded. Every migration makes a backup first, in data/backups/. A migration that fails is undone completely. If a migration file is edited after it has been applied, every command refuses to open the database.
- IDs are the same on every machine. If you and your teammate import the same PDF, you get the same IDs; a test checks this. The same file under a different book name is refused. A different file under the same name becomes a new version of that book.

What changed:
- New code:
  - storage/database.py: connections, roles, migrations, backups;
  - storage/files.py: the store for artifact files;
  - storage/repositories/: books and artifacts;
  - artifacts/identity.py, artifacts/provenance.py, artifacts/documents.py: IDs and hashes, build records, PDF import.
- New tests: 7 test files. The 30 attacks on the schema from Phase 2 are now a permanent test file.
- Changed:
  - main.py: the new medrag db and medrag import-pdf commands;
  - config.py: adds MEDRAG_DEVELOPER and the database paths;
  - the migration files: header comments only. This was the last safe moment to edit them, since their checksum is now recorded in every database.
- Removed: the empty storage/sqlite.py.
- One dependency made explicit: pypdfium2, which counts pages. It was already installed through docling, at the same version, so nothing new is downloaded.
- Docs: implementation-log.md has the full Phase 3 entry; data-model.md, architecture.md, README.md and .env.example are updated.

Not done yet:
- production.db starts empty. It gets data from the approved promote command in Phase 6, or from PostgreSQL in Phase 7. The log describes how that transfer will work.
- The publication records for syncing are Phase 7 work.
- The old search pipeline still runs unchanged on data/medrag.db. Phase 4 moves it onto the new databases.
- On Linux and macOS there is a very small window in which two simultaneous db init runs could replace a file. Windows doesn't have this gap.
- There is an untracked docs/claude_output/ folder that I didn't create. I left it alone.

Should I start Phase 4? That's the experiment specs, building the pipeline stages, locks and revisions, retrieval over chosen artifacts, and evaluation. Evaluation needs your ~50 test questions with PDF page numbers, so if they aren't ready I'd split it: experiments first (4a), evaluation once the questions exist (4b).
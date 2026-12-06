# MedRAG

Retrieval-augmented generation over Macedonian medical textbooks: Docling parsing with OCR cleanup,
heading-aware chunking, BAAI/bge-m3 embeddings, and hybrid (vector + BM25) search in SQLite.

The project is being turned into an experiment-driven system. The design is in
[docs/architecture.md](docs/architecture.md), with the detailed data model and experiment spec in
[docs/data-model.md](docs/data-model.md); [docs/implementation-log.md](docs/implementation-log.md) records what
each phase added and why.

## Setup

Requires [uv](https://docs.astral.sh/uv/) (`pip install uv` or the standalone installer). Python 3.12 or 3.13.

```bash
cd backend
uv sync              # creates backend/.venv from uv.lock (CUDA build of torch on Windows/Linux)
uv run pytest        # should pass before you change anything
uv run medrag        # prints the active settings and the device that will be used
```

Put the PDFs in `data/pdfs/` (not in git, they are copyrighted). Settings come from environment
variables; see [.env.example](.env.example). Set `MEDRAG_DEVELOPER` to your developer name.

## Databases

Each developer has two local SQLite databases in `data/`: `workspace.db` (all your work) and `production.db`
(the stable baseline, opened read-only by every ordinary command). Run from `backend/`:

```bash
export MEDRAG_DEVELOPER=dev1                 # PowerShell: $env:MEDRAG_DEVELOPER = "dev1"
uv run medrag db init                        # creates both databases; existing ones are only checked
uv run medrag import-pdf ../data/pdfs/pato-1.pdf --title "Патологија 1"   # book 'pato-1', identified by the file's hash
uv run medrag import-pdf ../data/pdfs/full.pdf
uv run medrag db status --verify             # roles, schema versions, books; re-hashes PDFs and artifact files
uv run medrag db migrate                     # after a `git pull` that adds a migration (backs up first)
```

`medrag db migrate --production` migrates `production.db`; it is the only command that writes that file.

## Legacy pipeline

Still the way to search until Phase 4 moves it onto the new databases. Run from `backend/`:

```bash
uv run python -m medrag.ingestion.parser ../data/pdfs/pato-1.pdf   # -> data/parsed/pato-1.{json,md,chunks.jsonl}
uv run python -m medrag.embedding.encoder                          # embed every data/parsed/*.chunks.jsonl into data/medrag.db
uv run python -m medrag.embedding.encoder --query "Кои се причините за анемија?" --book pato-1.pdf
```

`--mode vector|keyword|hybrid` (default hybrid), `--k`, `--book all`, `--prefix`: see `--help`.

## Development

```bash
uv run pytest                 # tests use a temporary database, never data/
uv run ruff check src tests   # lint
uv add <package>              # add a dependency (updates uv.lock; commit both files)
```

Libraries that change results (docling, docling-core, pypdfium2, transformers, sentence-transformers, torch,
torchvision, sqlite-vec) are pinned exactly in `backend/pyproject.toml`. Upgrading one is a deliberate change:
chunks and vectors built with different versions are not comparable.

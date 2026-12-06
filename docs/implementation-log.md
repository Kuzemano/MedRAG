# Implementation log

What each phase added to the project, and why. Updated at the end of every phase.
The phase descriptions (what was asked) are in [notes/Implementation-plan.md](notes/Implementation-plan.md);
this file records what was actually done, how it was verified, and what is left.

Every phase starts only after explicit approval from the project lead.

| Phase | Status |
| --- | --- |
| 0. Make the existing pipeline installable, runnable and tested | **Done** (2026-12-05) |
| 1. Project inspection and architecture | **Done** (2026-12-05); decisions D13–D24 approved 2026-12-06 |
| 2. Data model design (schema, IDs, experiment spec) | **Done** (2026-12-06) |
| 3. Local SQLite infrastructure | **Done** (2026-12-06), awaiting review |
| 4. Experiment registry, YAML configuration, minimal retrieval evaluation | Next, awaiting approval |
| 5. FAISS index management | Not started |
| 6. Experiment composition and evaluation | Not started |
| 7. Remote PostgreSQL synchronization | Not started (deferred: local first) |
| 8. Integration audit | Not started |

---

## Architecture decisions

Approved by the project lead on 2026-12-05 unless marked otherwise. Later phases implement them.

| # | Decision | Why | Status |
| --- | --- | --- | --- |
| D1 | **Artifact lineage is the core of the data model.** Every artifact (parsed document → chunk set → embedding set → index) records its parent artifacts and the settings that produced it. An experiment is a thin YAML file that references artifact IDs plus retrieval parameters. | "Composing" experiments then just means referencing existing artifacts and checking the references fit together, rather than building a separate mechanism. Lineage also tells you which artifacts become invalid when an upstream one changes. | Approved |
| D2 | **UUID plus fingerprints.** Each artifact gets a random UUID (identity), a *settings fingerprint* (hash of parent IDs + parameters + code version) and a *content hash*. | Without fingerprints, two developers who chunk the same book with the same settings get two "different" chunk sets, and neither can reuse the other's embeddings. With them, duplicates and sync conflicts are a hash comparison. | Approved; **refined by D13** (the ID itself comes from the content) |
| D3 | **Provenance includes the code version**: git commit, an uncommitted-changes flag, library versions, model revision. | `cleaning.py`'s rules are tuned by hand ("adjust the patterns when a new book breaks them"). Editing them changes the chunks while every config value stays the same. Phase 0 found a concrete case: the old repo's chunks came from a different parser version (see Phase 0 findings). | Approved |
| D4 | **The raw Docling output is the parse artifact**; cleaning is a separate, versioned step. | Today the document is cleaned in place before it is saved (`parser.py`, `parse()`), so any change to the cleaning rules means re-parsing the PDF on the GPU (300 MB for `full.pdf`). | Approved |
| D5 | **One keyword (BM25) index per chunk set.** | FTS5's `bm25()` computes term statistics over the whole table, and filtering with a join does not change that. With several chunk sets of the same book in one table, chunk set A's scores would depend on whether chunk set B is loaded, so results would change when unrelated data is imported. | Approved |
| D6 | **FAISS replaces sqlite-vec for dense search.** The embedding set (vectors + ordered chunk IDs) is the durable artifact; the FAISS index is derived from it and pinned to it by its manifest. Rebuilds stay explicit. | Embedding costs GPU time; building an exact index over a few thousand vectors takes milliseconds. sqlite-vec fixes the vector size per table (`float[1024]`) and keeps every vector inside the database. | Approved |
| D7 | **Naming**: indexes are named by their own ID, not by an experiment; experiment names are unique per developer. | `exp_001` would collide between developers, and `indexes/exp_001.faiss` ties an index to one experiment, which prevents reuse. | Approved |
| D8 | **production.db is attached read-only** to workspace connections (`ATTACH 'file:production.db?mode=ro'`); references across the two files are validated in code. | SQLite foreign keys cannot point into another file. Copying authoritative data into the workspace would duplicate it; attaching it read-only avoids that and makes accidental writes to production impossible at the database level. | Approved; **replaced by D14** (import copies rows) |
| D9 | **Phase 0 added; minimal retrieval evaluation moves into Phase 4.** | Phase 0: "preserve working functionality" can't be checked on code that doesn't run and has no tests. Evaluation: an experiment registry without an evaluation set only records runs that can't be compared. | Approved |
| D10 | **The project lead approves promotion** into the authoritative database. | Promotion must be an explicit, human-approved step. | Approved |
| D11 | Remote PostgreSQL layout (three databases vs one database with three schemas), and where vector/FAISS files live remotely. | One database with three schemas would allow promotion in a single transaction; Postgres cannot run a transaction across databases. | **Deferred** (local first) |
| D12 | Team size: `notes/start.md` says 3 people, CLAUDE.md says 2. | Affects the number of sandboxes and roles. | **Open** |

Proposed in Phase 1 and approved by the project lead on 2026-12-06 ("ok, continue with phase 2"); details and
alternatives: [architecture.md §11](architecture.md#11-decisions-needed). Phase 2 implements them in the data model.

| # | Proposal | Why | Status |
| --- | --- | --- | --- |
| D13 | Artifact ID = UUIDv5(type + content hash), content hash includes parent IDs. **Refines D2.** | Identical artifacts made by two developers get the same ID, so imports need no alias table and downstream references line up. Different content can never share an ID. | Approved (2026-12-06) |
| D14 | Using a production artifact = explicit import that copies its rows (and its ancestors' rows) into `workspace.db`; files are shared. **Refines D8.** | SQLite foreign keys cannot cross files. With content-derived, immutable IDs, copying is conflict-free and the copy is small; it is also the same operation Phase 7 needs for pulling. | Approved (2026-12-06) |
| D15 | Until Postgres exists, `production.db` is filled only by an explicit local `promote`, approved by the lead. | Gives a real baseline now; seeds the authoritative database later. | Approved (2026-12-06) |
| D16 | A chunk set covers a whole dataset (corpus). | Keeps everything downstream one-to-one, so validation is a simple chain. | Approved (2026-12-06) |
| D17 | Experiment spec: `base` / `build` / `use` / `from` / `recipe_from`, resolved into a lock; a changed lock creates a new revision. | Component experiments are one-line overrides of a baseline; composing reuses either an exact artifact or just its recipe, explicitly. | Approved (2026-12-06) |
| D18 | Specs in git under `experiments/<developer>/`; developer from `MEDRAG_DEVELOPER`. | Per-developer names never collide; specs are reviewed like code. | Approved (2026-12-06) |
| D19 | Plain `sqlite3` + numbered SQL migrations (Postgres-compatible tables, SQLite-only parts separate); no ORM. | Matches the existing code; fewer moving parts. | Approved (2026-12-06) |
| D20 | One FTS5 table per chunk set inside `workspace.db`. | Implements D5 while reusing the existing keyword search code. | Approved (2026-12-06) |
| D21 | Exact dense search (numpy) until FAISS arrives in Phase 5. | About 1,000 vectors; unblocks Phase 4 without pulling FAISS forward. | Approved (2026-12-06) |
| D22 | All local data under `data/` (`data/artifacts/…`). | One gitignored root, already configurable with `MEDRAG_DATA_DIR`. | Approved (2026-12-06) |
| D23 | Phase 4 may be split into 4a (experiments) and 4b (evaluation). | Phase 4 is the largest phase. | Approved (2026-12-06) |
| D24 | Existing data (`data/medrag.db`, `data/parsed/`, the old repo's files) is not imported; the baseline is rebuilt from the PDFs. | Its provenance is unknown (Phase 0 finding 1), and rebuilding takes minutes. | Approved (2026-12-06) |

---

## Phase 0: make the existing pipeline installable, runnable and tested

### Goal

Before any architecture change, turn the existing code into a package that installs from a lock file, runs from
any directory on machines with or without an NVIDIA GPU, and is covered by tests that capture its current
behaviour. **Parsing, chunking, embedding and search behaviour must not change.**

### Starting point

| Problem | Effect |
| --- | --- |
| `backend/pyproject.toml`, `backend/uv.lock`, `config.py` were empty | Nothing could be installed; `main.py` crashed on import (`settings` from an empty `config.py`) |
| `parser.py` used `from cleaning import ...` | Only worked when run from inside its own folder |
| `encoder.py` used a `sys.path.insert` hack | Only worked when run as a script; tests could not import it |
| `parser.py` hardcoded `AcceleratorDevice.CUDA` | Crashes on any machine without an NVIDIA GPU |
| `parser.py`'s `__main__` used `data/...` relative to the current directory | Only worked from the repo root |
| `tests/test_cleaning.py` was empty | No way to tell whether a change breaks anything |

### What was added or changed, and why

| File | Change | Why |
| --- | --- | --- |
| `backend/pyproject.toml` | Package definition (`medrag`, src layout, hatchling), dependencies, dev tools (pytest, ruff), `medrag` command, pytest and ruff settings. | Makes `from medrag... import ...` work from anywhere and gives both developers the same environment. |
| | **Exact pins** for docling, docling-core, transformers, sentence-transformers, torch, torchvision, sqlite-vec, matching the versions the pipeline was developed with (same as the old repo's requirements.txt). | These libraries decide the parsed text, chunk boundaries, token counts and vectors. An unnoticed upgrade would silently make new artifacts incomparable with old ones (D3). Without pins, uv resolved docling 2.156 and transformers 5.26. |
| | torch/torchvision come from the PyTorch CUDA 13.0 index on Windows and Linux. | PyPI only has CPU-only torch for Windows; parsing and embedding would silently run on the CPU. The CUDA wheels also run on machines without a GPU. |
| | Dropped `chromadb` and `pymupdf*` from the old requirements. | Not used anywhere in the code. |
| `backend/uv.lock` (generated), `backend/.python-version` | Locked versions for every package (137 packages); Python 3.13. | Identical installs on both machines (`uv sync --locked`). The empty placeholder lock file had to be replaced: uv refuses to read an empty one. |
| `backend/src/medrag/config.py` | `Settings` (environment, data dir, database path, device) read from `MEDRAG_*` environment variables at call time; `resolve_device()` picks cuda → mps → cpu for `auto`. | One place for machine-specific settings. An explicitly requested device that isn't available raises an error instead of silently falling back to a 20× slower CPU run. |
| | **Deliberately not in config:** chunk size, embedding model, top-k. | These are experiment parameters. They go into experiment YAML in Phase 4; an environment variable that silently changes chunking would break reproducibility. |
| `backend/src/medrag/main.py` | Uses `load_settings()`; prints data dir, database and resolved device. | It crashed before. Phase 4 turns it into the experiment CLI. |
| `backend/src/medrag/ingestion/parser.py` | Package import of `cleaning`; `device` parameter (default from `MEDRAG_DEVICE`, auto-detected) instead of hardcoded CUDA; `__main__` uses the configured data directory; module docstring with usage. | Runs from any directory and on any machine. Same device on this machine (CUDA), so same output. |
| `backend/src/medrag/embedding/encoder.py` | Removed the `sys.path` hack; paths and device from config; usage text updated to `python -m medrag.embedding.encoder`. | Same as above. |
| `backend/src/medrag/storage/db.py` | Default database path from config (`MEDRAG_DB` still works). | One definition of where data lives. |
| `backend/src/medrag/storage/schema.sql` | Comment fix only (`database/db.py` → `storage/db.py`). | |
| `backend/tests/` | 66 tests in 5 files plus `conftest.py` (below). | Captures today's behaviour so later phases can show they preserved it. |
| `.env.example` | All `MEDRAG_*` variables with explanations. | Documents the configuration; nothing loads `.env` automatically (use `uv run --env-file`). |
| `.gitignore` | Added `.pytest_cache/`, `.ruff_cache/`. | |
| `README.md` | Setup in a few commands, pipeline commands, development commands. | The real test is a teammate cloning the repo and running it from the README alone. |
| `docs/notes/Implementation-plan.md` | Phase 0 added to the checklist and as a section, typo fixed (`[ ] [ ] Phase 3`), "Plan amendments" listing D1–D12. Original phase prompts unchanged. | The plan now reflects the approved decisions. |
| `CLAUDE.md` | Stack list corrected (sqlite-vec + FTS5 are what's in use; FAISS approved but not implemented), Phase 0 added to the workflow, pointer to this log. | It listed FAISS as existing, which was not true. |

### Tests (`backend/tests/`)

All tests run against a temporary data directory and database (`conftest.py` sets `MEDRAG_DATA_DIR`,
`MEDRAG_DB` and `MEDRAG_DEVICE=cpu` for every test), so they can never touch `data/`.

| File | What it covers |
| --- | --- |
| `test_cleaning.py` | Junk-text and junk-heading detection, heading levels for every numbering style (chapter, Roman, letter, numbered, sub-letter, captions, lead-ins), paragraph joining, and `clean_document` end to end on a synthetic document (front matter dropped, chapter title merged, bullet stripped, list item demoted, junk removed, split paragraph rejoined). |
| `test_chunking.py` | `attach_lead_ins` (copy, move-and-drop, no crossing into another section, stray OCR colon ignored); the chunk record format the encoder expects (`chunk_index`, `embed_text` = headings + text, `n_tokens`). |
| `test_storage.py` | Characterization of the current storage: schema creation is idempotent; whole-word vs prefix keyword search; document filter; exact nearest neighbour with one-hot vectors; hybrid RRF ordering; neighbour expansion and passage merging; re-storing a document replaces its rows in all search tables; `fts_query` and `rrf`. |
| `test_config.py` | Defaults, overrides, validation, device auto-detection and the "explicit but unavailable device is an error" rule (torch mocked). |
| `test_package.py` | Every module imports; `python -m medrag.main` and `python -m medrag.embedding.encoder --help` run from a directory outside the repo. |

### Bugs found and fixed

1. **Redirected output crashed on Windows.** When output goes to a pipe or file, Windows Python encodes it as
   cp1252, which has no Cyrillic. `encoder --help` crashed, and so would `--query ... > results.txt` (the
   search results are Macedonian text). Both entry points now switch stdout to UTF-8. Found by `test_package.py`.
2. **A chunk/vector count mismatch would silently drop data.** `store()` paired chunks and vectors with
   `zip()`, which stops at the shorter list. Now `zip(..., strict=True)`: a mismatch raises an error.

### Verification

| Check | Result |
| --- | --- |
| `uv run pytest` | **66 passed** |
| `uv run ruff check src tests` | **All checks passed** |
| `uv run medrag` | Runs; device `auto -> cuda` on the RTX 3060 |
| **Parsing unchanged:** `pato-1.pdf` parsed by the original committed code (git `HEAD`, run as a script) and by the Phase 0 package, same environment | `pato-1.chunks.jsonl`, `pato-1.md` and `pato-1.json` are **byte-identical** |
| **Embedding and storage unchanged:** the chunks embedded and stored by the original encoder and by the package encoder into two separate databases | All 338 chunk rows identical; all vectors **bit-identical** |
| Search, all three modes, output redirected to a file | Works (this crashed before the UTF-8 fix) |

Baseline for later phases (`pato-1.pdf`, RTX 3060, CUDA, fp16):

- 338 chunks; tokens min/avg/max 53 / 362 / 534; `chunks.jsonl` SHA-256 `2b72613ae5d8b6831d2526f0e178b22f4a6fa8ad85e9249890ad11899d95b550`
- Cleaning: front_matter 32, junk_text 110, junk_headings 2, empty_formulas 5, merged_headings 4, demoted_headings 2, joined_paragraphs 70
- Parse ≈ 20–27 s; embedding 338 chunks ≈ 6 s

### Findings for later phases

1. **The old repo's artifacts were produced by different code.** `../MedRAG/data/parsed/pato-1.chunks.jsonl`
   has a different field order and differs from today's output in 307 of 338 chunks (text, headings, pages),
   with the same docling version. The old `medrag.db` and `full.json` therefore cannot be treated as
   equivalent to artifacts made by this code. If they are imported later (to avoid re-parsing the 300 MB
   `full.pdf`), their provenance must be recorded as unknown. To decide in Phase 2/3.
2. **fp16 vectors are not exactly unit length** (squared norm down to 0.9995). sqlite-vec's cosine distance is
   unaffected, but a FAISS inner-product index would be: re-normalize in fp32 before indexing (Phase 5).
3. **`во` is not in the stopword list** in `storage/db.py`, although it is one of the most common Macedonian
   words. Adding it changes keyword retrieval, so it should be an evaluated experiment, not a silent fix.
4. **Keyword search ranks an unrelated passage first** for the sample question "Кои се причините за анемија?"
   (a passage on leukocyturia in urine, pages 102–103); vector and hybrid search find the erythrocyte chapter.
   This is the kind of difference the Phase 4 evaluation will measure.
5. **GPU parsing was deterministic** on this machine (two runs, byte-identical output). That supports content
   hashes (D2), but CPU vs GPU or different machines may differ; content hashes will detect it.
6. The embedding model name and the chunk size are still constants, duplicated in `parser.py` and
   `encoder.py`. They become experiment parameters in Phase 4.

### Deliberately not changed in Phase 0

- **Chunking still lives in `parser.py`** (`chunking.py` stays empty). It moves when chunk sets become artifacts (Phase 3).
- **The storage design** (integer IDs, documents keyed by file name, re-embedding overwrites a document's chunks).
  It is replaced in Phase 3; `test_storage.py` records the current behaviour for comparison.
- **Empty placeholders**: `.github/workflows/ci.yml`, `.pre-commit-config.yaml`, PR/issue templates, `CODEOWNERS`,
  `storage/sqlite.py`, `retrieval/`, `generation/`.

### Remaining limitations

- **No CI yet.** `.github/workflows/ci.yml` is empty, and GitHub reports an empty workflow file as invalid once
  pushed. A CI run needs a CPU-only torch setup to stay small; not decided yet.
- **`uv` is not on PATH** on the lead's machine: `pip` installed it to
  `%APPDATA%\Python\Python313\Scripts`. Use `python -m uv ...`, add that folder to PATH, or install uv with the
  standalone installer.
- Verified only on Windows, Python 3.13, with an NVIDIA GPU. CPU-only and macOS paths are covered by unit tests
  with a mocked torch, not by a real run. Python 3.12 is allowed but untested.
- The CUDA 13.0 torch build needs a recent NVIDIA driver; with an older driver torch reports no CUDA and
  `auto` falls back to the CPU.
- `test_chunking.py` loads the bge-m3 tokenizer (from the Hugging Face cache, or downloaded once).
- Only `pato-1.pdf` was run end to end; `full.pdf` goes through the same code.

### How to run

```bash
cd backend
uv sync --locked                                     # or: python -m uv sync --locked
uv run pytest
uv run ruff check src tests
uv run medrag
uv run python -m medrag.ingestion.parser ../data/pdfs/pato-1.pdf
uv run python -m medrag.embedding.encoder
uv run python -m medrag.embedding.encoder --query "Кои се причините за анемија?" --book pato-1.pdf
```

---

## Phase 1: project inspection and architecture

### Goal

Describe the current system, find what can be reused and what is missing, and propose how the target
architecture fits onto the existing project, with **the database and the experiment structure as the priority**
(the lead's instruction for this phase). Inspection only: no code changes.

### What was added, and why

| File | Change | Why |
| --- | --- | --- |
| `docs/architecture.md` | **New.** The current execution flow; gaps; the artifact model (lineage, identity, recipe fingerprints, provenance, immutability rules, compatibility checks); the experiment structure (component vs system experiments, YAML spec, resolution into a lock, revisions, evaluation); the two databases and the file store; how today's code maps onto the target; the proposed directory structure; the revised phase plan; risks; decisions needed. | Phases 2–8 all implement this design, so it needs one place that stays current, instead of being spread over phase entries in this log. |
| `docs/implementation-log.md` | Phase 1 entry; proposed decisions D13–D24. | Record of the phase. |
| `docs/notes/Implementation-plan.md` | Phase 1 ticked; pointer to the architecture document. | |
| `README.md` | Link to `docs/architecture.md`. | |

No code, dependencies or data were changed, so no tests were needed; the Phase 0 suite (66 tests) is unchanged.

### Findings from the inspection (beyond Phase 0's)

1. **The corpus is small**: about 1,035 chunks over both books (`pato-1.pdf`: 105 pages, 338 chunks).
   One embedding set of the corpus is about 4 MB; a parse is 5–10 MB of JSON. Exact search is enough, and storing
   chunk text once per chunk set costs only a few MB, so the design avoids clever de-duplication.
2. **Docling output is deterministic** on this machine (Phase 0: byte-identical across runs, no timestamps in the
   JSON). Content hashes are therefore a practical identity for parses (D13).
3. **`chunks_trgm` is filled on every insert but never queried.** It is dropped in Phase 3.
4. **Two approved decisions can be simplified** once IDs come from content (D13): random UUIDs (D2) would need an
   alias table whenever two developers produce the same artifact, and cross-file references (D8) cannot be enforced
   by SQLite. Hence D13 and D14 as refinements, pending approval.
5. **A component cannot always be reused as an artifact.** In the plan's scenario (A: chunking, B: embedding, …),
   B's embedding sets were built on B's chunk set; if A's chunk set wins, only B's *recipe* can be reused. The spec
   therefore distinguishes `from` (exact artifact) from `recipe_from` (rebuild with that recipe), and validation
   rejects `from` when the upstream differs.
6. **Evaluation risk: printed vs PDF page numbers.** Gold labels must use the page numbers the PDF viewer shows,
   because retrieval reports Docling's PDF page numbers. Phase 4 will check every gold quote against its gold pages.

### Remaining open items

- Decisions D13–D24 (proposed) and D12 (team size).
- **The evaluation set has to be written by people**: about 50 questions in the `eval/options.txt` format, with
  PDF page numbers. Phase 4's evaluation depends on it.

### Next

Phase 2: the concrete schema (every table, column, key and constraint), the hashing and ID rules, the YAML spec
schema, the lock format and migration `0001_initial.sql` as reviewable SQL. Design only; starts after approval.

---

## Phase 2: data model design

### Goal

Turn the approved architecture into a concrete design that Phases 3 and 4 can implement without further design
decisions: every table with its keys and constraints, the ID and hashing rules, the experiment spec format,
resolution into a lock, and the validation rules. Design only: nothing runs the new schema yet, and no existing
code changed.

### What was added, and why

| File | Change | Why |
| --- | --- | --- |
| `backend/src/medrag/storage/migrations/0001_initial.sql` | **New.** 24 tables + the `artifact_edges` view, in SQL that SQLite and PostgreSQL both accept (D19). | The schema as reviewable SQL, in the place where Phase 3's migration runner will apply it, so there is no copy to drift. |
| `backend/src/medrag/storage/migrations/0001_initial.sqlite.sql` | **New.** 27 SQLite-only triggers. | Immutability enforced by the database: artifacts, revisions and finished evaluation runs cannot be updated. |
| `docs/data-model.md` | **New.** Conventions; table reference with an ER diagram; ID and hashing rules; artifact versioning; the experiment spec (every stage, parameter and default); inheritance; examples; resolution and the lock; the validation rules V1–V19 (which ones the database enforces, which the code); evaluation metrics; migration policy; dependencies by phase; the design check; open points. | The detailed reference for Phases 3–4. `architecture.md` stays the overview. |
| `docs/architecture.md` | Status updated (D13–D24 approved); dataset, builds, lock and table list brought in line with the Phase 2 design; links to `data-model.md`. | One consistent design. |
| `docs/implementation-log.md` | D13–D24 approved; D2 and D8 marked as refined/replaced; this entry. | |
| `docs/notes/Implementation-plan.md` | Phase 2 ticked; amendment 13 (D13–D24). | |
| `README.md` | Link to `docs/data-model.md`. | |

### Design choices made in this phase (within the approved decisions)

1. **Artifact rows hold only content-determined columns; builds are a separate table** (`artifact_builds`).
   Two developers who build the same artifact then hold *identical* artifact rows (import never conflicts), and a
   second build adds a build row as evidence of reproducibility. Consequences: file names of PDFs, the Docling
   version and the evaluation file's name are recorded in the build, not in the artifact.
2. **No separate dataset table**: a chunk set's document list (`chunk_set_documents`) *is* the dataset. Two
   tables fewer, same guarantees.
3. **Composite foreign keys enforce lineage in the database itself.** A vector can only map to a chunk of its
   embedding set's own chunk set. An experiment revision can only combine an embedding set, a sparse index and a
   dense index that sit on its own chunk set. An evaluation result can only refer to a question of its run's
   evaluation set. The application checks the same rules earlier, to give helpful messages; the database is the
   backstop that holds no matter which code writes.
4. **The lock is typed columns, not key-value rows** (`experiment_revisions`), which is what makes point 3
   possible. Stage provenance (own / base / from / recipe_from / use; built / cached / referenced) is a small
   separate table.
5. **The evaluation set is not part of the lock.** The lock describes the pipeline; one revision can be
   evaluated on several evaluation sets.
6. **Each chunk set's BM25 index is a contentless FTS5 table** (`rowid` = chunk ordinal): the index without a
   second copy of the text. Verified: BM25 works on contentless tables in SQLite 3.50.4.
7. **Source files are hashed with line endings normalized** in recipe fingerprints. Git on Windows checks out
   CRLF, so the same code would otherwise look different on two machines.
8. **`DOUBLE PRECISION` instead of `REAL`** for metrics. In PostgreSQL `REAL` is single precision.
9. **Backup before every migration** as the practical form of "reversible" for SQLite. `production.db` is
   migrated only by an explicit, approved command.

### Verification

A throwaway script (not part of the project) applied both migration files to an in-memory SQLite 3.50.4
database. It built a small lineage with real IDs (2 books, 2 chunk sets, an embedding set, 2 sparse indexes, a
config, an experiment revision, an evaluation run), then attacked every rule: **30 of 30 checks passed**.
The full list is in [data-model.md §11](data-model.md#11-design-check). Highlights:

- the database rejects a lock that combines an embedding set built on chunk set A with chunk set B;
- it rejects a vector mapped to a chunk of another chunk set;
- it rejects any update to chunks, artifacts, revisions and finished runs;
- it rejects any write through a read-only `production.db` connection.

The Phase 0 test suite (66 tests) is unaffected; no project code changed.

### Remaining limitations and open points

- The portable SQL has not been run on a real PostgreSQL server (Phase 7).
- Importing finished evaluation runs will need care with the "only while running" triggers (decide in Phase 6/7).
- Deleting artifacts and cleaning up unused files: a later command.
- D12 (team size) is still open; the schema does not depend on it.
- **The evaluation set still has to be written** (about 50 questions, PDF page numbers). Phase 4 needs it.

### Next

Phase 3: local databases. Migration runner (checksums, backups), `open_workspace()` /
`open_production()` (read-only, role check), repositories, identity/hashing/provenance utilities, the artifact
file store, and `medrag db init`, `medrag db status`, `medrag import-pdf`. Tests for isolation, read-only
production, idempotent initialization, immutability, referential integrity and ID determinism. Starts after
approval.

---

## Phase 3: local SQLite infrastructure

### Goal

Create the two local databases from the Phase 2 migrations and build everything later phases write through:
connections that cannot confuse the two files, a read-only production database, migrations with backups,
repositories, the identity and provenance rules, and the artifact file store. The first real artifact type,
the document version, is created by `medrag import-pdf`. **The existing pipeline is unchanged** (it still uses
`data/medrag.db`; Phase 4 moves it onto the new databases).

### What was added or changed, and why

| File | Change | Why |
| --- | --- | --- |
| `storage/database.py` | **New.** `open_workspace()` (read-write) and `open_production()` (`mode=ro` + `query_only`); role check on every open (`db_meta.role`); migration runner (discovery, checksums with line endings normalized, one transaction per migration, refuses edited or unknown migrations, refuses pending ones with the command to run); backups through SQLite's backup API; `init_database()` (builds under a temporary name, renames when complete; an existing file is only checked); `migrate_database()`; `transaction()`; `describe_database()` for status. | Implements architecture §6.1 and data-model §9. Opening the wrong file, an edited migration or an out-of-date schema is an error with a message saying what to do, never something that is silently worked around. |
| `storage/files.py` | **New.** Artifact file store: atomic write (temporary file, hash, rename), read-only after writing, same content again is a no-op, different content under an existing name is an error, `verify()` / `read_bytes()` re-hash on load (V14); paths are relative, `/`-separated and confined to `data/artifacts/`. | Phase 4 writes parses and vectors through it. Nothing in Phase 3 stores files yet; it is tested on its own. |
| `storage/repositories/` | **New.** `CorpusRepository` (books, document versions) and `ArtifactRepository` (registry, builds, fingerprint lookup = the build cache, files, ancestors/descendants over `artifact_edges`). Repositories never open transactions; the operation that calls them does. | CLAUDE.md principle 7: SQL stays behind data-access classes. Experiments and evaluations get theirs in Phase 4. |
| `artifacts/identity.py` | **New.** Canonical JSON, content hashes, UUIDv5 IDs (artifacts, documents, chunks, questions, revisions), recipe fingerprints, source hashes with CRLF normalized. | Data-model §3, as pure functions. Non-finite numbers and non-string keys are rejected, since they have no stable JSON form. |
| `artifacts/provenance.py` | **New.** Git commit and uncommitted-changes flag (for `backend/src`, `pyproject.toml`, `uv.lock` only), Python, platform, pinned library versions, device and GPU name. Git missing → `"unknown"`, never an error. | Data-model §3.5. No host names, user names or paths: provenance is shared. |
| `artifacts/documents.py` | **New.** `import_pdf()`: checks it is a PDF, hashes it, counts pages, copies it into `data/pdfs/` if it is elsewhere, and in one transaction registers the book, the document version artifact and its build. | The first artifact type, and what every later phase starts from. |
| `main.py` | `medrag` now has subcommands: `db init`, `db status [--verify]`, `db migrate [--production]`, `import-pdf`. Plain `medrag` still prints the settings, now with the state of both databases. Expected errors print `error: …` and exit with 1. | The commands asked for in this phase. |
| `config.py` | `MEDRAG_DEVELOPER` (validated; required only by commands that record who did something); `workspace_db`, `production_db`, `artifacts_dir`, `backups_dir`, all derived from `MEDRAG_DATA_DIR`; `ConfigError`. `MEDRAG_DB` (legacy) may not point at the new databases. | Paths are configured in one place, and the two databases have no separate path settings, so they cannot end up being the same file. |
| `storage/migrations/0001_initial*.sql` | Header comments only: "applied by the runner, never edit once applied". | Last chance to change their text: from now on their checksum is recorded in every database. They had never been applied to a real database. |
| `storage/sqlite.py` | **Removed** (empty placeholder). | Replaced by `database.py`, as planned in architecture §8. |
| `pyproject.toml`, `uv.lock` | `pypdfium2==5.15.2` listed explicitly. | It counts pages. It was already installed (a docling dependency) at the same version, so no new package; the explicit pin makes it a deliberate dependency and records it in provenance. |
| `tests/` | 164 new tests in 7 new files; `conftest.py` gained `settings`, `initialized`, `workspace`, `production` and `make_pdf` fixtures and sets `MEDRAG_DEVELOPER=tester`. | Below. |
| `.env.example`, `README.md` | `MEDRAG_DEVELOPER`; the database commands. | |
| `docs/data-model.md`, `docs/architecture.md` | Status, backup location, dependency table, implemented open point (PDFs located by hash). | Kept in line with what was built. |

### Design choices made in this phase (within the approved decisions)

1. **Production is read-only twice over.** SQLite's `mode=ro` makes the file unwritable through the connection,
   and `PRAGMA query_only` is a second guard. A test switches `query_only` off and shows that writes still fail.
   The only code path that opens `production.db` for writing is `medrag db migrate --production`.
2. **`db init` never modifies an existing database**, not even to migrate it. It reports pending migrations and
   names the command. So "initialize" can be run any number of times without risk, and changing a schema is
   always a separate, deliberate step with a backup.
3. **A new database appears only when it is complete.** It is built as `<name>.init-tmp` and renamed into place,
   so an interrupted or failed init leaves no half-initialized file (tested with a broken migration).
4. **Migrations are executed statement by statement inside one transaction**, because `executescript()` commits
   any open transaction first; a failing migration is rolled back completely (tested). The checksum normalizes
   line endings, so a Windows checkout is not mistaken for an edited migration.
5. **`import-pdf` copies the PDF into `data/pdfs/`** when it is elsewhere (never overwriting a different file of
   the same name), because later commands find PDFs by hash there. If a PDF with that content is already in
   `data/pdfs/` under any name, nothing is copied.
6. **Re-importing is a no-op and adds no build row.** A second build row is meant as evidence that an expensive
   artifact was reproduced; re-hashing the same file proves nothing new.
7. **A book's title is the one thing `import-pdf` may change**, and only when `--title` is given (titles are
   mutable by design; IDs and slugs are not).

### Tests (`backend/tests/`)

Every test runs in a temporary data directory (`conftest.py`); `test_tests_use_a_temporary_data_directory`
checks that the databases are not inside the repository.

| File | Tests | What it covers |
| --- | --- | --- |
| `test_database.py` | 35 | Both databases created with the right roles, 25 tables, 27 triggers, the view; init idempotent and byte-for-byte non-modifying; init refuses the other role and non-MedRAG files; failed init leaves no file; open before init; **swapped files detected**; **5 kinds of write refused on production** (insert, delete, DDL, drop, pragma), even with `query_only` off; transactions roll back and do not nest; migration discovery and malformed folders; CRLF checksums; edited migration and newer database refused; pending migration blocks opening until migrated; backup made first and holds the old data; failing migration rolled back with the backup named; production migrated only when asked; SQL splitting with triggers; paths with spaces and Cyrillic; `MEDRAG_DB` may not point at the new databases. |
| `test_schema.py` | 33 | The Phase 2 design check as a permanent suite, against a database made by the real runner: composite foreign keys (V1, V2, V4–V7, V16), the lock checks (V7, V8), immutability triggers (V17) and mutable metadata, evaluation-run rules, ancestors/descendants, contentless per-chunk-set BM25 index, IDs consistent with their content hashes. |
| `test_identity.py` | 37 | **Pinned IDs and hashes** (namespace, document version, document, chunk, question, revision, fingerprint); canonical JSON form; NaN and non-string keys rejected; no Unicode normalization; type, parents and every recipe input change the ID/fingerprint, key order does not; CRLF-insensitive source hashes. |
| `test_import_pdf.py` | 19 | Book, version, artifact and build rows with the expected IDs; copy into `data/pdfs/` or not; re-import no-op; same file found under another name; same file under another slug refused; new file = new version; existing file never overwritten; titles; invalid files; developer required; a failure inside the transaction writes nothing; production refuses imports; **two developers importing the same PDF get the same IDs**; workspace writes leave `production.db` byte-identical; re-init keeps imported data. |
| `test_files.py` | 13 | Atomic, read-only writes; streaming copy; same content no-op; different content refused; tampering, truncation and deletion detected; paths outside the store rejected; failed write leaves nothing. |
| `test_cli.py` | 13 | `db status` before init; `db init` twice; developer name required and validated; `import-pdf` + `db status --verify`, including a deleted PDF; errors exit 1 with `error:`; `db migrate` up to date (no backup); swapped files reported by status; help; the command runs from outside the repo. |
| `test_provenance.py` | 8 | Pinned-library list equals the exact pins in `pyproject.toml`; installed versions; git present, outside a repo, and missing; no host name, user name or home path in provenance. |

### Verification

| Check | Result |
| --- | --- |
| `uv run pytest` | **230 passed** (66 from Phase 0, unchanged, plus 164 new) |
| `uv run ruff check src tests` | **All checks passed** |
| Manual run in a temporary data directory: `db status` → `db init` → `db init` → `import-pdf ../data/pdfs/pato-1.pdf` (twice) → the same file with `--slug other` → `db status --verify` → `db migrate` → `medrag` | All as expected: databases created, then "not modified"; `pato-1` imported (105 pages, version `39b604b8-6d77-55ee-97e6-0c00e2db2a3c`), then "already imported"; other slug refused; verify found the PDF; migrate "up to date" |
| Real `data/` directory | Not touched: no `workspace.db` or `production.db` was created there. `data/medrag.db` and `data/parsed/` unchanged. |

### Initializing your databases

From `backend/` (PowerShell: `$env:MEDRAG_DEVELOPER = "dev1"`):

```bash
export MEDRAG_DEVELOPER=dev1
uv run medrag db init
uv run medrag import-pdf ../data/pdfs/pato-1.pdf
uv run medrag import-pdf ../data/pdfs/full.pdf
uv run medrag db status --verify
```

### Remaining limitations

- **`production.db` is created empty.** It gets content from the lead-approved local `promote` (Phase 6, D15) or
  from PostgreSQL (Phase 7). How the PostgreSQL refresh will work: a logical transfer, never a file copy. Rows
  are read through the repositories and written in dependency order (documents → artifacts → per-type rows →
  experiments → evaluations), in one transaction, as the same import operation as D14. That works because the
  schema uses only types both engines share: text UUIDs, ISO timestamps as text, JSON as text, 0/1 integers,
  `DOUBLE PRECISION`. Not built yet (Phase 7, deferred by the lead).
- **No publication metadata yet** (`publications` table): it belongs to Phase 7, when there is a sandbox to publish to.
- **No per-type repositories beyond the corpus** (parses, chunk sets, embedding sets, experiments, evaluations):
  Phase 4, together with the builders that write them.
- On Linux/macOS, `rename()` replaces an existing file, so `db init` and the file store rely on a check made just
  before renaming. Windows refuses such a rename outright. For a single-user command this gap is theoretical.
- `db status --verify` hashes every PDF of the right size (0.3 s for the 300 MB `full.pdf` on the lead's machine).
- The legacy pipeline (`storage/db.py`, `data/medrag.db`) still runs and is still covered by `test_storage.py`.

### Next

Phase 4 (may be split into 4a/4b, D23): builders (parse, chunk set, embedding set, sparse index) on top of
this phase's store and repositories; experiment specs, resolution, locks and revisions; retrieval over chosen
artifacts; the evaluation set and metrics. **Needs the evaluation questions** (about 50, PDF page numbers) for 4b.
Starts after approval.

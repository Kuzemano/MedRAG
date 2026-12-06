# MedRAG architecture

**Status:** Phase 1 design, 2026-12-05. Decisions D13–D24 ([§11](#11-decisions-needed)) approved 2026-12-06.
Phase 3 (2026-12-06) implemented §6 (the two databases, file store) and the identity rules of §4.2–4.4.
The detailed schema, ID and hashing rules and the experiment spec format are in
[data-model.md](data-model.md) (Phase 2). All decisions are listed in
[implementation-log.md](implementation-log.md#architecture-decisions).

Focus: **the database and the experiment structure.** Everything else (FAISS, remote sync) is built on them.

---

## 1. The system today (after Phase 0)

```
data/pdfs/*.pdf
   │  ingestion/parser.py  PDFParser.parse()
   │    Docling convert (layout + heading hierarchy, no OCR: the PDFs already carry an old OCR text layer)
   │    cleaning.clean_document()        ← edits the document IN PLACE
   │    HybridChunker (bge-m3 tokenizer, 512 tokens, merge_peers) → attach_lead_ins()
   ▼
data/parsed/<stem>.json (cleaned DoclingDocument) · .md · .chunks.jsonl
   │  embedding/encoder.py  embed() with BAAI/bge-m3 (fp16 on GPU, normalized)  →  store()
   │    DELETE the book's old chunks, INSERT new ones   ← overwrites
   ▼
data/medrag.db (one SQLite file)
   documents(id INTEGER, source = file name UNIQUE)
   chunks(id INTEGER, document_id, chunk_index, headings, pages, text, embed_text, n_tokens, model)
   vec_chunks (sqlite-vec, float[1024], cosine)   chunks_fts (FTS5, BM25)   chunks_trgm (FTS5 trigram, unused)
   │  storage/db.py
   │    vector_search · keyword_search (stopwords, optional prefix) · hybrid_search (RRF over 30 + 30 candidates)
   │    expand_hits: every hit plus ±1 neighbouring chunks, adjacent windows merged into one passage
   ▼
printed passages (encoder.py --query)
```

There is no reranking, no generation and no evaluation code. Every parameter (model, 512 tokens, 30 candidates,
RRF k=60, window ±1) is a constant in the code.

Corpus size: `pato-1.pdf` 105 pages / 338 chunks, `full.pdf` ≈ 700 chunks, so about 1,000 chunks in total.
One embedding set of the whole corpus is ≈ 4 MB of vectors; one Docling parse is 5–10 MB of JSON.
**Everything fits comfortably on a laptop; exact (brute-force) search is fast enough and no data needs clever
de-duplication.**

## 2. Gaps

| Gap | Consequence |
| --- | --- |
| No artifact identity: integer IDs, documents keyed by file name | Two developers' data cannot be merged; nothing can be referenced across machines |
| Re-embedding overwrites a document's chunks | Earlier results cannot be reproduced; two chunkings cannot coexist |
| Parameters are constants in code | An experiment cannot be described, stored, repeated or compared |
| No provenance | Phase 0 found the old repo's chunks came from a different parser version, with no record of it |
| Cleaned (not raw) Docling output is saved | Changing a cleaning rule means re-parsing the PDF on the GPU |
| One BM25 index over every chunk | Scores of one chunking would depend on what else is loaded (D5) |
| Search code mixes SQL and retrieval logic (`storage/db.py`) | Retrieval cannot run against a chosen chunk set or index |
| No evaluation set and no metrics | Experiments cannot be judged |
| One database file | No separation between the stable baseline and experimental work |

## 3. Target: five ideas

1. **Everything an experiment uses is an immutable artifact or config, with an ID derived from its content.**
   Same content ⇒ same ID on every machine. Different content ⇒ different ID. Nothing is ever updated in place.
2. **Artifacts form a lineage graph.** Each artifact records exactly which artifacts it was built from.
   Validating an experiment means walking that graph.
3. **An experiment is a YAML spec (the intent) that resolves to exact artifact IDs (the lock).**
   The same idea as `pyproject.toml` → `uv.lock`: you write "chunks of 384 tokens", the system records
   "chunk set `3f1c…`". Re-running the lock reproduces the result.
4. **Evaluation is independent of chunking.** Gold answers are PDF pages plus a quote, never chunk IDs, so any two
   experiments evaluated on the same evaluation set can be compared.
5. **Two databases with fixed roles, one shared file store.** `workspace.db` is where work happens;
   `production.db` is the stable baseline and is opened read-only. Bulky files (Docling JSON, vectors, FAISS) live
   in `data/artifacts/`, named by artifact ID, written once.

## 4. Artifact model

### 4.1 Lineage

```
                 ┌────────────────────┐
 PDF file ─────► │ document version   │  (SHA-256 of the PDF bytes)
                 └─────────┬──────────┘
                           │ 1 per PDF and parse recipe
                 ┌─────────▼──────────┐
                 │ parse              │  raw Docling JSON (no cleaning)                       file
                 └─────────┬──────────┘
 dataset ──────────────────┤ = a set of document versions (the corpus of an experiment)
                 ┌─────────▼──────────┐
                 │ chunk set          │  cleaning + chunking of every parse in the dataset    rows in SQLite
                 └───┬────────────┬───┘
          ┌──────────▼───┐    ┌───▼──────────┐
          │ embedding set│    │ sparse index │  BM25 (FTS5) over this chunk set only            table in SQLite
          └──────┬───────┘    └──────────────┘
          ┌──────▼───────┐
          │ dense index  │  FAISS, from Phase 5 (until then: exact search over the embedding set) file + manifest
          └──────────────┘

 Configs (no parents, ID = hash of their parameters):  retrieval config · rerank config
 Evaluation set (ID = hash of the questions file)
```

| Artifact | What it is | Built from | Recipe (parameters) | Stored | Build cost |
| --- | --- | --- | --- | --- | --- |
| document version | one exact PDF file | – | – | `data/pdfs/` + row | – |
| parse | raw DoclingDocument | document version | docling version, OCR on/off, heading options | `data/artifacts/parses/<id>.json` | high (GPU, ~30 s to minutes) |
| dataset | the set of books an experiment covers | document versions | – | the chunk set's document list (`chunk_set_documents`), no table of its own | – |
| chunk set | cleaned, chunked text of a dataset | one parse per document version | cleaning rules, max tokens, merge peers, lead-in handling, embed-text format, tokenizer | rows (`chunks`) | low (seconds) |
| embedding set | one vector per chunk, in a recorded order | chunk set | model, model revision, dtype, normalization, document/query prefixes | `data/artifacts/embeddings/<id>.npy` + chunk-ID order | medium (GPU, seconds to minutes) |
| sparse index | BM25 index of one chunk set | chunk set | tokenizer | FTS5 table in `workspace.db` | low |
| dense index | FAISS index (Phase 5) | embedding set | index type, metric | `data/artifacts/indexes/<id>.faiss` + manifest | very low |
| retrieval config | how to search | – | mode, candidates per retriever, RRF k, top-k, stopword list, prefix matching, neighbour window | row | – |
| rerank config | reranker settings | – | model, revision, top-n | row | – |
| evaluation set | questions with gold pages and quotes | document versions | – | `eval/datasets/*.jsonl` (git) + rows | – |

**Why chunk sets cover a whole dataset (D16):** this keeps everything downstream one-to-one
(chunk set → embedding set → index), so validating an experiment is a straight chain, not a set of lists.
Adding a book means re-chunking (seconds) and re-embedding (about a minute) the corpus. The expensive step,
parsing, stays per book and is reused.

### 4.2 Identity (D13, refines D2)

- **Artifact ID = UUIDv5(project namespace, artifact type + content hash).** It is a real UUID, but computed rather
  than random.
- The **content hash** covers the artifact's content **and the IDs of its parents**, so lineage is part of identity.
  Examples: a document version hashes the PDF bytes; a chunk set hashes its parse IDs plus every chunk in canonical
  JSON; an embedding set hashes its chunk-set ID, its chunk order and the vector bytes.
- Consequences:
  - Two developers who produce the same chunk set get the **same ID**. Importing the other's copy is a no-op, and
    all their downstream references line up. With random UUIDs (D2 as written), the same content would get two IDs,
    and every import would need an alias table.
  - Different content can never share an ID, so a conflict ("same ID, different data") can only mean corruption,
    which is checked by re-hashing.
  - The GPU, the driver or fp16 can make vectors differ in the last bits between machines. Those become different
    embedding sets (correct: their search results can differ), and their identical recipes show that they are
    equivalent.
- **Chunk IDs** = UUIDv5(chunk set ID + document version + chunk index): stable, and unique across chunk sets.
- **Experiments and evaluation runs** are events, not content: they get random UUIDv4 IDs plus readable names (§5).

### 4.3 Recipe fingerprint and provenance

Every build of an artifact is recorded separately (`artifact_builds`). A second build that produces the same
artifact, e.g. by the other developer, adds a row: evidence that the artifact is reproducible. Each build records:

- **Recipe fingerprint** = hash of (step name, parameters in canonical form, parent IDs, hash of the source files
  that implement the step, versions of the libraries the step uses). It has two jobs:
  - **Build cache.** Before building, look up an artifact with the same fingerprint and reuse it. This is how
    "parse once, reuse everywhere" works without anyone copying IDs around.
  - **Staleness report.** If `cleaning.py` has been edited since a chunk set was built, today's fingerprint
    differs from the recorded one. `medrag status` reports the chunk set as *outdated relative to the current
    code*. It stays valid and usable, and is never rebuilt automatically.
- **Provenance:** git commit, an uncommitted-changes flag, device, developer, timestamp, duration, library
  versions, model revision (D3). Results from code with uncommitted changes are allowed, but are flagged in every
  comparison.

### 4.4 Rules that keep artifacts trustworthy

1. Artifact rows are inserted once and never updated (enforced by `BEFORE UPDATE` triggers that raise an error).
   Only experiment metadata such as status, description and tags is mutable.
2. Artifact files are written to a temporary name, hashed, renamed to `<id>.<ext>` and marked read-only.
   They are re-hashed when loaded; a mismatch is an error, never a silent rebuild.
3. A reference to an artifact that does not exist is an error. Artifacts are built only when a spec says
   `build:` and the user runs the experiment; nothing is rebuilt automatically.
4. Deleting an artifact is an explicit command that refuses while anything still references it.

### 4.5 Compatibility checks (run before every experiment)

| Check | Catches |
| --- | --- |
| The chunk set's parses are exactly one parse per document version of the experiment's dataset | Mixing books, or two parses of one book |
| embedding set → chunk set = the experiment's chunk set | Embeddings built from different chunks (the plan's "embedding from B only if built on A's chunk set") |
| dense index → embedding set = the experiment's embedding set; its manifest's chunk order = the embedding set's order; its file hash matches | Stale or foreign FAISS index, wrong vector-to-chunk mapping |
| sparse index → chunk set = the experiment's chunk set | Keyword search over different chunks than dense search |
| retrieval mode needs its indexes: dense needs a dense index (or exact search), keyword needs a sparse index, hybrid needs both over the same chunk set | Half-configured hybrid search |
| The query encoder matches the embedding set: same model, **revision**, normalization, dtype policy and **query/document prefixes** | Same-dimension but incompatible vectors (e.g. multilingual-e5 needs `query:` / `passage:` prefixes, bge-m3 does not). Matching dimensions alone is never accepted. |
| The evaluation set's documents are all in the dataset | Gold pages pointing at a book the experiment cannot retrieve |
| Every referenced artifact exists in `workspace.db`, and its file hash matches | Missing or corrupted files |

## 5. Experiments

### 5.1 Component and system experiments

- A **component experiment** varies one stage, for example the chunk size. Every other stage is inherited from a
  base experiment, so the component is always evaluated inside a complete, fixed pipeline.
- A **system experiment** combines stages chosen from several experiments.
- Both are the same kind of record. The difference is only how the spec fills its stages. "Parents" are the
  experiments a spec inherits from or takes stages from, so provenance comes for free.

### 5.2 The spec (YAML, D17)

One file per experiment: `experiments/<developer>/<name>.yaml`, tracked in git. Names are unique per developer
(D7); the full name is `<developer>/<name>`. Every stage is filled in one of five ways:

| Keyword | Meaning |
| --- | --- |
| `build: {…}` | Use this recipe. Reuses an existing artifact with the same recipe fingerprint, otherwise builds it. |
| `use: <artifact-id>` | Exactly this artifact. |
| `from: <experiment>` | Exactly the artifact that experiment used for this stage. |
| `recipe_from: <experiment>` | That experiment's recipe for this stage, built on *this* experiment's upstream artifacts. |
| `base: <experiment>` (top level) | Start from that experiment's whole spec; the stages listed here override it. |

Baseline (what the code does today):

```yaml
name: baseline
description: Pipeline as of Phase 0
dataset: [pato-1.pdf, full.pdf]           # resolved to document-version IDs (PDF hashes)

parse:     {build: {ocr: false, heading_max_level: 4}}
chunking:  {build: {cleaning: default, max_tokens: 512, merge_peers: true, lead_ins: true, embed_text: headings+text}}
embedding: {build: {model: BAAI/bge-m3, dtype: float16, normalize: true}}
sparse_index: {build: {tokenizer: unicode61}}
retrieval: {mode: hybrid, candidates: 30, rrf_k: 60, top_k: 5, window: 1, stopwords: mk-v1, prefix: false}
reranking: {enabled: false}
evaluation: {eval_set: qa_v1}
```

Component experiment: change one thing, keep everything else:

```yaml
name: chunk-384
base: baseline
chunking: {build: {max_tokens: 384}}       # merged over the baseline recipe
```

Resolution: the parses are reused (same recipe, found by fingerprint). The chunk set is new. The embedding set and
sparse index are inherited *recipes*, so they are built on the new chunk set. Nothing from the baseline is
overwritten.

The plan's grid "Embedding A1/A2 × dense/hybrid" is four small files:

```yaml
name: e5-hybrid
base: baseline
embedding: {build: {model: intfloat/multilingual-e5-large, query_prefix: "query: ", doc_prefix: "passage: "}}
# e5-dense: same, plus  retrieval: {mode: vector}
```

System experiment: take the best component from each experiment:

```yaml
name: combined-q1
base: baseline
chunking:  {from: chunk-384}               # that exact chunk set
embedding: {recipe_from: e5-hybrid}        # e5's recipe, re-built on chunk-384's chunks
retrieval: {from: rerank-test}
reranking: {from: rerank-test}
```

`embedding: {from: e5-hybrid}` would be **rejected** here: e5-hybrid's embedding set was built on the baseline
chunk set, not on chunk-384's. The error says so and suggests `recipe_from`. This is the plan's rule "embedding set
from B, provided it was generated from the selected chunk set", and the reason to distinguish reusing an
*artifact* from reusing a *recipe*: components developed on different upstream data usually need the recipe.

### 5.3 Resolution, plan and run

- `medrag plan <experiment>`: resolve the spec, run every check in §4.5, and print, stage by stage, what will be
  **reused** (and from where) and what will be **built**. It changes nothing.
- `medrag run <experiment>`: the same, then build the missing artifacts, record the lock and run the evaluation.
  An expensive build (a parse) is listed in the plan before anything starts.
- **The lock**: the resolved experiment stores, for each stage, the artifact or config ID and its origin
  (`built`, `reused`, `from <experiment>`, `recipe_from <experiment>`, `use`). The evaluation set is not part of
  the lock: the lock describes the pipeline, and one revision can be evaluated on several evaluation sets.
- **Revisions (D17):** if the YAML is edited and resolves to a different lock, the next run creates
  revision 2 instead of overwriting revision 1. Running an unchanged spec again adds another evaluation run to the
  same revision.
- Experiment status: `draft → completed | failed`, plus an `archived` flag. Mutable: description, tags, status,
  notes. Immutable: the lock of a revision.

### 5.4 Evaluation (Phase 4 minimal, Phase 6 complete)

- **Evaluation set**: `eval/datasets/qa_v1.jsonl` (format in `eval/options.txt`): question, book, gold PDF pages,
  gold quote, answerable or not. It is registered by file hash, so editing it creates a new evaluation set rather
  than silently changing old scores.
- **Evaluation run**: experiment revision + evaluation set + code version. It stores:
  - metrics in **long format** (`metric`, `k`, `value`: Hit@5, Recall@10, MRR, latency, …), so new metrics need no
    schema change;
  - **per-question results** (retrieved passages with book, pages, chunk IDs and scores), so differences between
    experiments can be inspected question by question.
- A passage counts as a hit if its page range overlaps the gold pages of the same document version. This works for
  every chunk set.
- Comparisons are only allowed between runs on the **same evaluation set**.

## 6. Databases and files

### 6.1 The two databases

|  | `workspace.db` | `production.db` |
| --- | --- | --- |
| Role | all local work: imported documents, artifacts, experiments, evaluations | stable baseline: a snapshot of the authoritative data |
| Schema | the same (one schema, one set of migrations) | the same |
| Opened by ordinary commands | read-write | **read-only** (`file:…?mode=ro`): SQLite itself refuses writes |
| Written by | every command | only an explicit, lead-approved command (D10): local `promote` now (D15), `pull-production` from Postgres in Phase 7 |

Protection against mixing them up:

- Each database stores its role (`workspace` / `production`) in a metadata table. Opening one where the other is
  expected is an error.
- Paths come from config (`MEDRAG_DATA_DIR`), and there are separate open functions; no command takes a raw path.
- Tests confirm that ordinary operations cannot write to production.

### 6.2 Using a production artifact in the workspace (D14, refines D8)

**An explicit `import` copies the artifact's rows and its ancestors' rows from `production.db` into
`workspace.db`. Files are not copied; both databases point to the same file in `data/artifacts/`.**

- Why copy instead of referencing across files (D8 as written): SQLite foreign keys cannot point into another file,
  so cross-file references could only be checked by our own code, everywhere, forever. Because IDs come from
  content and artifacts never change, copying rows is conflict-free: the same ID always means the same data,
  and importing twice is a no-op. The duplication is small, metadata and chunk text (a few MB). The large files
  are shared.
- This is the same operation as pulling from a developer sandbox later (Phase 7), so it is built once.
- `production.db` is still never written by ordinary work.

### 6.3 File store

```
data/                              (gitignored; moved with MEDRAG_DATA_DIR)
├── pdfs/                          input PDFs
├── workspace.db
├── production.db
├── backups/                       <name>-before-<NNNN>-<timestamp>.db, made by every migration
└── artifacts/                     immutable, content-addressed, shared by both databases
    ├── parses/<id>.json
    ├── embeddings/<id>.npy           + <id>.chunks.json   (row → chunk ID)
    └── indexes/<id>.faiss            + <id>.manifest.json (Phase 5)
```

The current `data/medrag.db` and `data/parsed/` are retired (D24).

### 6.4 Tables (details: [data-model.md §2](data-model.md#2-tables))

| Group | Tables |
| --- | --- |
| Metadata | `db_meta` (role, developer), `schema_migrations` |
| Corpus | `documents` (logical book), `document_versions` (one PDF file) |
| Artifacts | `artifacts` (id, type, content hash: content only), `artifact_builds` (recipe, fingerprint, provenance, one row per build), `artifact_files`, plus one table per type with its own columns and foreign keys to its parents: `parses`, `chunk_sets` + `chunk_set_documents` (the dataset), `chunks`, `embedding_sets` + `embedding_rows` (vector → chunk), `sparse_indexes`, `dense_indexes`, `retrieval_configs`, `rerank_configs`. The view `artifact_edges` lists every parent → child link. |
| Experiments | `experiments` (owner, name, mutable metadata), `experiment_revisions` (the lock, as typed columns with composite keys), `experiment_stages` (provenance of each stage) |
| Evaluation | `eval_sets`, `eval_questions`, `eval_runs`, `eval_metrics`, `eval_results` |
| Search (derived, never synced) | one contentless FTS5 table per sparse index (D20) |

Lineage lives in **typed foreign keys** (so SQLite enforces it) and is exposed through **one view** (so walking the
graph is a single query). It is never stored twice.

**Migrations (D19):** plain `sqlite3` with numbered SQL files (`0001_initial.sql`, …) and a
`schema_migrations` table. Tables are written in the subset of SQL that PostgreSQL also accepts (text UUIDs, ISO
timestamps, JSON as text), so Phase 7 can reuse them. SQLite-only parts (immutability triggers, FTS5 tables) are
kept in separate files, because Postgres writes those differently. No ORM. A migration may add tables and columns
but must not rewrite artifact content, because that would break the content hashes.

## 7. How the existing code maps onto the target

| Today | Becomes | Phase |
| --- | --- | --- |
| `ingestion/parser.py` `PDFParser.parse` | the **parse** builder: Docling conversion only, saves the raw JSON | 4 |
| `cleaning.clean_document` | unchanged; called by the **chunk-set** builder on a copy of the parse | 4 |
| `PDFParser.chunk`, `attach_lead_ins` | moved into `ingestion/chunking.py` (the empty placeholder); used by the chunk-set builder | 4 |
| `encoder.load_model`, `embed` | unchanged; used by the **embedding-set** builder and the query encoder | 4 |
| `encoder.store` (delete + insert) | removed: artifacts are inserted once | 4 |
| `db.fts_query`, `keyword_search` | `retrieval/sparse.py`, against one sparse index table | 4 |
| `db.rrf`, `hybrid_search` | `retrieval/hybrid.py`, unchanged logic | 4 |
| `db.vector_search` (sqlite-vec) | `retrieval/dense.py`: exact search over the embedding set (4), then FAISS (5) | 4–5 |
| `db._EXPAND_SQL`, `expand_hits` | `retrieval/expand.py`, keyed by chunk set + document version | 4 |
| `db.connect`, `transaction`, `schema.sql` | `storage/database.py` (two roles, migrations) + `storage/migrations/` | 3 |
| `chunks_trgm` (filled, never queried) | dropped | 3 |
| `config.py` | + developer name (`MEDRAG_DEVELOPER`) and database paths | 3 |
| `main.py` | the `medrag` command: `db init`, `import-pdf`, `plan`, `run`, `list`, `show`, `compare`, `status` | 3–6 |
| `tests/test_storage.py` (characterizes the old storage) | rewritten against the new retrieval modules, keeping the same expected rankings | 4 |

## 8. Directory structure (proposed)

The current layout (`backend/src/medrag/<stage>/`) stays. New parts are marked **new**.

```
RestructuredMedRag/
├── backend/src/medrag/
│   ├── config.py                    + MEDRAG_DEVELOPER, database paths
│   ├── main.py                      `medrag` command (subcommands)
│   ├── ingestion/                   pure functions, no database
│   │   ├── parser.py                Docling conversion only
│   │   ├── cleaning.py
│   │   └── chunking.py              chunk(), attach_lead_ins() (moved from parser.py)
│   ├── embedding/encoder.py         load_model(), embed()
│   ├── retrieval/                   new: dense.py, sparse.py, hybrid.py, expand.py, pipeline.py
│   ├── storage/                     persistence only
│   │   ├── database.py              new: open_workspace(), open_production(read_only=True), migrate()
│   │   ├── migrations/0001_initial.sql (+ .sqlite.sql)   new (written in Phase 2)
│   │   ├── files.py                 new: artifact file store (atomic write, hash, verify, read-only)
│   │   └── repositories/            new: corpus.py, artifacts.py, experiments.py, evaluations.py
│   ├── artifacts/                   new
│   │   ├── identity.py              content hashes, UUIDv5 IDs, recipe fingerprints
│   │   ├── provenance.py            git commit, uncommitted-changes flag, library versions, device
│   │   ├── documents.py             import_pdf (Phase 3): PDF -> document version
│   │   └── builders.py              parse, chunk set, embedding set, sparse index (dense index: Phase 5)
│   ├── experiments/                 new
│   │   ├── spec.py                  YAML loading and validation
│   │   ├── resolver.py              base / build / use / from / recipe_from → lock
│   │   ├── validation.py            the checks in §4.5
│   │   └── runner.py                plan, run
│   ├── evaluation/                  new: datasets.py (QA loading), metrics.py, compare.py
│   └── generation/                  later
├── backend/tests/                   one test module per new module, isolated temp databases
├── experiments/<developer>/*.yaml   new: experiment specs (in git)
├── eval/datasets/qa_v1.jsonl        new: written by you (in git)
└── data/                            gitignored, see §6.3
```

`storage/sqlite.py` (empty) is dropped in favour of `storage/database.py`. Dependencies added when first needed:
PyYAML and pydantic (spec validation) in Phase 4, `faiss-cpu` in Phase 5. Exact search over about 1,000 vectors
does not need a GPU index.

## 9. Phase plan (revised)

Phases 2–4 are the core: the data model and the experiment system. Each phase ends with tests, an update to
the implementation log, and your approval.

| Phase | Delivers | Done when |
| --- | --- | --- |
| **2. Data model design** | Every table with columns, keys and constraints; the hashing and ID rules in detail; the YAML spec schema; the lock format; the validation rules as a checklist; migration 0001 as reviewable SQL (not executed). | You approve the schema. |
| **3. Local databases** | `workspace.db` and `production.db` created from migrations; role checks; read-only production; repositories; ID, hash and provenance utilities; file store; `medrag db init`, `medrag import-pdf`, `medrag db status`. | Tests show isolation, read-only production, idempotent init, immutability triggers, foreign keys, ID determinism. |
| **4. Experiments + minimal evaluation** | Builders (parse, chunk set, embedding set, sparse index); spec loading; resolver (`base/build/use/from/recipe_from`); validation; `plan`/`run`; locks and revisions; retrieval modules over chosen artifacts (exact dense search); evaluation sets, Hit@k / Recall@k / MRR, per-question results; `list`/`show`. The baseline experiment reproduces today's rankings. **May be split into 4a (experiments) and 4b (evaluation).** | Baseline runs end to end; the Phase 0 ranking tests pass against the new modules; incompatible combinations are rejected with clear errors. |
| 5. FAISS | Dense index artifacts with manifests; validation on load; explicit rebuild command; fp32 re-normalization; sqlite-vec removed. | A returned FAISS position resolves to the correct chunk (exact-match test). |
| 6. Composition + comparison | `from` / `recipe_from` across experiments, provenance views, `medrag compare`, grids (e.g. 2 embeddings × 2 retrieval modes), local `promote` into `production.db`. | The plan's scenario 2 works end to end. |
| 7. Remote PostgreSQL | Deferred (D11). The same migrations, publish/pull built on the import operation of §6.2. | – |
| 8. Audit | As in the plan. | – |

## 10. Risks

| Risk | Where it bites | Mitigation |
| --- | --- | --- |
| **No evaluation set** | Phase 4 can compute nothing meaningful | Start writing questions now (about 50 is enough to begin) |
| **Printed vs PDF page numbers** | Gold labels written against the book's printed page numbers will not match retrieval, which uses PDF page numbers | Gold pages are **PDF page numbers as the PDF viewer shows them**; Phase 4 checks that every gold quote is found on its gold pages |
| Duplicate data | Chunk text stored once per chunk set; rows copied on import | Measured: a few MB per chunk set; large files are never copied |
| Conflicting IDs | Two developers creating artifacts independently | Content-derived IDs (D13): no collisions, and identical artifacts merge naturally. Experiments: random UUIDs plus per-developer names. |
| Stale FAISS index | Index built from another or an older embedding set | Manifest pins the embedding set ID and file hashes, checked on load; rebuild is explicit (Phase 5) |
| Incompatible artifacts that look compatible | Same dimension, different model, revision or prefixes | The checks in §4.5; dimension alone is never accepted |
| Code edits change results silently | `cleaning.py` heuristics, library upgrades | Step source hashes in the recipe fingerprint; exact library pins (Phase 0); flag for uncommitted changes |
| Production modified by accident | Experiments writing to the baseline | Read-only open, role check, explicit approved promote, tests |
| Schema changes break hashes | A migration rewrites artifact rows | Migrations may add, never rewrite, artifact content |
| Too much machinery for two people | Slows the actual research | No ORM, about 25 small tables, exact search until Phase 5; every phase must make an experiment easier to run |

## 11. Decisions needed

My recommendation is the first option in each row.

| # | Decision | Recommended | Alternative |
| --- | --- | --- | --- |
| D13 | Artifact IDs | UUIDv5 of type + content hash (refines D2) | Random UUIDv4 + content hash + alias table for duplicates |
| D14 | Using production artifacts in the workspace | Explicit import that copies rows; files shared (refines D8) | Cross-file references, validated by our code |
| D15 | How `production.db` gets data before Postgres exists | Explicit local `promote`, approved by the lead; seeds the authoritative database in Phase 7 | Stays empty until Phase 7 |
| D16 | Chunk set scope | Whole dataset (corpus) | One chunk set per book, combined later |
| D17 | Experiment spec | `base` / `build` / `use` / `from` / `recipe_from`, a lock, automatic revisions | Only explicit artifact IDs; a changed spec must get a new name |
| D18 | Where specs live | `experiments/<developer>/<name>.yaml` in git; developer from `MEDRAG_DEVELOPER` | Specs stored only in the database |
| D19 | Database access | Plain `sqlite3`, numbered SQL migrations; tables in a Postgres-compatible subset, SQLite-only parts separate | SQLAlchemy + Alembic |
| D20 | Sparse index | One FTS5 table per chunk set inside `workspace.db` | A file-based BM25 library |
| D21 | Dense search before Phase 5 | Exact search over the embedding set (numpy) | Bring FAISS forward into Phase 4 |
| D22 | Files | Everything under `data/` (`data/artifacts/…`) | A separate `storage/` folder at the repo root |
| D23 | Phase 4 size | Allow splitting into 4a (experiments) and 4b (evaluation) | One phase |
| D24 | Existing data (`data/medrag.db`, `data/parsed/`, the old repo's files) | Not imported; the baseline is rebuilt from the PDFs | Import with provenance marked unknown |

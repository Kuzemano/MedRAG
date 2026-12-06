# Data model and experiment specification

**Status:** Phase 2 design, 2026-12-06. **Phase 3 implemented the databases** (migration runner, roles, identity,
provenance, file store, corpus; see [implementation-log.md](implementation-log.md#phase-3-local-sqlite-infrastructure));
Phase 4 implements the experiment spec. The overview and the reasoning are in [architecture.md](architecture.md); this document is
the detailed reference.

The schema itself is in two migration files, which are the source of truth for tables and constraints:

- [`backend/src/medrag/storage/migrations/0001_initial.sql`](../backend/src/medrag/storage/migrations/0001_initial.sql):
  tables, keys and the lineage view, in SQL that SQLite and PostgreSQL both accept.
- [`backend/src/medrag/storage/migrations/0001_initial.sqlite.sql`](../backend/src/medrag/storage/migrations/0001_initial.sqlite.sql):
  SQLite-only immutability triggers.

Contents: [1 Conventions](#1-conventions) · [2 Tables](#2-tables) · [3 Identity and hashing](#3-identity-and-hashing) ·
[4 Versioning](#4-artifact-versioning) · [5 Experiment spec](#5-experiment-spec-yaml) ·
[6 Resolution and lock](#6-resolution-and-the-lock) · [7 Validation](#7-validation-rules) ·
[8 Evaluation](#8-evaluation) · [9 Migrations](#9-migrations) · [10 Dependencies](#10-dependencies) ·
[11 Design check](#11-design-check) · [12 Open points](#12-open-points-for-later-phases)

---

## 1. Conventions

| What | Form |
| --- | --- |
| IDs | `TEXT`, lowercase canonical UUID. Artifacts: UUIDv5 computed from content (§3). Experiments and evaluation runs: random UUIDv4. |
| Hashes | `TEXT`, lowercase hex SHA-256 |
| Timestamps | `TEXT`, UTC ISO 8601 ending in `Z` (`2026-12-06T10:00:00.000000Z`), set by the application |
| JSON | `TEXT`, canonical JSON (§3.1), written only by the application |
| Booleans | `INTEGER` 0/1 |
| Paths | relative to the data directory, `/` separators (`artifacts/parses/<id>.json`) |
| Developer | free-text name from `MEDRAG_DEVELOPER` (lowercase letters, digits, `-`, `_`); any number of developers |

**The import rule.** Artifact tables (`artifacts` and the per-type tables) contain *only columns determined by
the artifact's content*. How, when and by whom it was built goes to `artifact_builds`. So two databases that
hold the same artifact ID always hold identical artifact rows, and importing an artifact never conflicts.
The only possible conflict is a human naming one, such as the same PDF registered under two different book slugs,
and that is reported, never resolved silently.

## 2. Tables

25 tables (24 in the migration plus `schema_migrations`, created by the runner) and one view.

```mermaid
erDiagram
    documents ||--o{ document_versions : "has versions"
    document_versions ||--o{ parses : "parsed into"
    parses ||--o{ chunk_set_documents : "used in"
    chunk_sets ||--|{ chunk_set_documents : "covers"
    chunk_sets ||--|{ chunks : "contains"
    chunk_sets ||--o{ embedding_sets : "embedded as"
    embedding_sets ||--|{ embedding_rows : "maps vectors"
    chunks ||--o{ embedding_rows : "vector of"
    chunk_sets ||--o{ sparse_indexes : "BM25 index"
    embedding_sets ||--o{ dense_indexes : "FAISS index"
    experiments ||--o{ experiment_revisions : "revisions"
    experiment_revisions }o--|| chunk_sets : "uses"
    experiment_revisions }o--o| embedding_sets : "uses"
    experiment_revisions }o--o| sparse_indexes : "uses"
    experiment_revisions }o--o| dense_indexes : "uses"
    experiment_revisions }o--|| retrieval_configs : "uses"
    experiment_revisions }o--o| rerank_configs : "uses"
    experiment_revisions ||--|{ experiment_stages : "provenance"
    experiment_revisions ||--o{ eval_runs : "evaluated by"
    eval_sets ||--|{ eval_questions : "contains"
    eval_runs }o--|| eval_sets : "on"
    eval_runs ||--o{ eval_metrics : "metrics"
    eval_runs ||--o{ eval_results : "per question"
```

Every per-type table (`document_versions`, `parses`, `chunk_sets`, `embedding_sets`, `sparse_indexes`,
`dense_indexes`, `retrieval_configs`, `rerank_configs`, `eval_sets`) has exactly one row in `artifacts` with
the same ID and matching type. Each artifact also has one or more rows in `artifact_builds`, and zero or more in
`artifact_files`.

### Metadata

| Table | One row is | Notes |
| --- | --- | --- |
| `db_meta` | the database itself (exactly one row) | `role` = `workspace` or `production`. Checked on every open, so the two files can never be swapped. Immutable. |
| `schema_migrations` | an applied migration | version, file checksum, time. Created by the runner (§9). |

### Corpus and artifacts

| Table | One row is | Key relationships and rules |
| --- | --- | --- |
| `documents` | a logical book (`pato-1`) | ID from the slug, so the same slug gives the same ID everywhere. Title is editable; ID and slug are not. |
| `artifacts` | any artifact | `(type, content_hash)` unique. Nothing else. |
| `artifact_builds` | one production of an artifact | recipe, recipe fingerprint, provenance, who and when. Indexed by fingerprint: this is the build cache. |
| `artifact_files` | a file of an artifact | name, path, SHA-256, size. Files are written once, read-only, re-hashed on load. |
| `document_versions` | one exact PDF | `sha256` of the bytes. The file is found on disk by hash, not by name (names differ between machines). |
| `parses` | raw Docling JSON of one document version | file `docling_json`. No cleaning applied. |
| `chunk_sets` | cleaned + chunked text of a set of document versions | counts only; the content is in `chunk_set_documents` and `chunks`. |
| `chunk_set_documents` | one document of a chunk set | **This is the dataset.** Primary key (chunk set, document version): one parse per book. The composite key to `parses` guarantees the parse is of that book. |
| `chunks` | one chunk | `ordinal` (position in the chunk set) and `chunk_index` (position in its book). The composite key guarantees its book belongs to its chunk set. Indexed for neighbour expansion. |
| `embedding_sets` | one vector per chunk of one chunk set | model, **model revision**, dims, normalization, text field, document/query prefixes. File `vectors` (`.npy`, float32). |
| `embedding_rows` | vector position → chunk | Composite keys guarantee every vector maps to a chunk of **the same chunk set** the embedding set was built from. |
| `sparse_indexes` | a BM25 index over one chunk set | The index is a contentless FTS5 table `fts_<id without hyphens>`, `rowid = chunks.ordinal`. Derived and SQLite-only, built explicitly, never copied. |
| `dense_indexes` | a FAISS index over one embedding set | Phase 5. Files `faiss` and `manifest`. |
| `retrieval_configs` | a set of search parameters | mode and top-k as columns; the rest (candidates, RRF k, window, prefix, **full stopword list**) as JSON. ID from the parameters. |
| `rerank_configs` | reranker settings | model, revision, parameters. ID from the parameters. |
| `eval_sets` | one version of a question file | ID from the questions' content: an edited file is a new evaluation set. |
| `eval_questions` | one question | gold PDF pages, gold quote, answerable flag; book required unless unanswerable. |
| view `artifact_edges` | a parent → child link | Derived from the typed keys above, so lineage is stored once. Ancestors and descendants are one recursive query. |

### Experiments and evaluation

| Table | One row is | Key relationships and rules |
| --- | --- | --- |
| `experiments` | an experiment (one spec file) | `(owner, name)` unique. Editable: description, tags, status (`draft`, `completed`, `failed`, `archived`), last error. |
| `experiment_revisions` | **a lock**: one fully resolved pipeline | Typed columns for the chunk set, embedding set, sparse index, dense index, retrieval config and rerank config. **Composite keys make the database reject an inconsistent pipeline**, e.g. an embedding set or sparse index belonging to another chunk set. At least one of dense or sparse retrieval must be possible. Immutable. |
| `experiment_stages` | the provenance of one stage of a revision | `spec_source` (own, base, from, recipe_from, use) + source revision, and `obtained` (built, cached, referenced). |
| `eval_runs` | one evaluation of a revision on an evaluation set | status `running` → `completed`/`failed`. Only a running run can change, and never its inputs. |
| `eval_metrics` | one metric of a run | long format (`hit@5`, `mrr`, …), so new metrics need no schema change. Insert only while running. |
| `eval_results` | one question's result in a run | ranked passages as JSON, first hit rank, latency. Composite key guarantees the question belongs to the run's evaluation set. |

**Not in 0001:** sync tables such as `publications` (Phase 7, when there is something to publish to).

## 3. Identity and hashing

Implemented in Phase 3 as `medrag/artifacts/identity.py`; `tests/test_identity.py` pins known values so that a
change to any rule below fails the tests.

### 3.1 Canonical JSON

`json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))`, encoded as UTF-8. NaN and
infinity are rejected. Text is hashed exactly as produced (no Unicode normalization), because Docling's output
is deterministic and changing it would change the content.

### 3.2 IDs

```
NAMESPACE  = uuid5(NAMESPACE_URL, "medrag:artifacts:v1")       # fixed forever; changing it changes every ID
artifact   = uuid5(NAMESPACE, f"{type}:{content_hash}")
chunk      = uuid5(NAMESPACE, f"chunk:{chunk_set_id}:{document_version_id}:{chunk_index}")
question   = uuid5(NAMESPACE, f"eval_question:{eval_set_id}:{qid}")
document   = uuid5(NAMESPACE, f"document:{slug}")
revision   = uuid5(NAMESPACE, f"revision:{experiment_id}:{lock_hash}")
experiment, eval run, build = uuid4()                          # events, not content
```

### 3.3 Content hash per artifact type

`content_hash = sha256(canonical JSON of {"type": …, "parents": {…}, "content": {…}})`. Parent IDs are always
included, so lineage is part of identity. Large content enters as the SHA-256 of its bytes.

| Type | parents | content |
| --- | --- | --- |
| document_version | – | `pdf_sha256` |
| parse | document_version | `docling_json_sha256` |
| chunk_set | the parses, by document version | SHA-256 over the chunks in ordinal order, each as canonical JSON of `document_version_id, chunk_index, headings, page_start, page_end, text, embed_text, n_tokens` |
| embedding_set | chunk_set | model, model revision, dims, normalized, text field, prefixes, SHA-256 of the chunk-ID order, SHA-256 of the float32 vector bytes |
| sparse_index | chunk_set | tokenizer, text field (the index is a deterministic function of these) |
| dense_index | embedding_set | index type, metric, SHA-256 of the FAISS file |
| retrieval_config, rerank_config | – | all parameters (stopword lists expanded to the full word list) |
| eval_set | the document versions it refers to | SHA-256 over the questions in file order, books resolved to document-version IDs |

### 3.4 Recipe fingerprint (the build cache)

```
recipe_fingerprint = sha256(canonical JSON of {
    "step": "chunk_set", "step_version": 1,
    "params": {…all parameters, defaults filled in…},
    "parents": {…parent artifact IDs…},
    "code": {"medrag/ingestion/cleaning.py": sha256, "medrag/ingestion/chunking.py": sha256},
    "libraries": {"docling-core": "2.108.0", "transformers": "5.9.0"}
})
```

- **Source files are hashed with line endings normalized to `\n`.** Git on Windows checks files out with CRLF,
  so without normalizing, the same code would get different fingerprints on two machines.
- Uses: (1) before building, look for an existing artifact with this fingerprint and reuse it; (2) `medrag status`
  recomputes fingerprints with today's code and libraries and reports artifacts that are *outdated relative to
  the current code*, naming the file that changed. Outdated artifacts stay valid and are never rebuilt
  automatically.
- Parameters that do not change the output (e.g. Docling's batch sizes and thread count) are left out.
  The embedding batch size is kept, because padding with fp16 can change the last bits.

### 3.5 Provenance (JSON in `artifact_builds`, `experiment_revisions` and `eval_runs`)

`git_commit`, `git_dirty` (uncommitted changes), `python`, `platform`, `device` (and GPU name), `libraries`
(the pinned ones), `model_revision` where relevant, `duration_s`. No host names or user paths.
If git is unavailable, the fields are `"unknown"` and results are flagged in comparisons like uncommitted work.

## 4. Artifact versioning

- **Nothing is edited.** A different PDF, parse, chunking, set of vectors, parameter set or question file is a
  different artifact with a different ID. The triggers in `0001_initial.sqlite.sql` reject updates.
- **Books have versions**: a new scan or edition of `pato-1` is a new `document_versions` row under the same
  `documents` row. Experiment specs name books by slug; if a book has several versions, the spec must say which
  one (§5.4).
- **The question file has versions**: editing `qa_v1.jsonl` registers a new evaluation set the next time it is
  used. Old runs keep pointing at the old one, and comparisons across the two are refused.
- **Configs** are identified by their parameters: two experiments with equal retrieval settings share one
  retrieval config.
- **Experiments have revisions**: editing a spec so that it resolves to different artifacts creates revision
  *n + 1*. Edits that change nothing (comments, description) reuse the revision.
- **Outdated vs invalid**: an artifact whose code or libraries have changed since its build is *outdated*: still
  valid and reproducible from its recorded provenance, reported by `medrag status`. An artifact whose file does
  not match its recorded hash is *invalid*: an error, never rebuilt silently.
- **Deleting** an artifact (a later phase) is an explicit command, refused by the foreign keys while anything
  still uses it.

## 5. Experiment spec (YAML)

### 5.1 Files and names

- One file per experiment: `experiments/<developer>/<name>.yaml`, in git. The file name must equal `name`.
- You run only your own specs (`<developer>` = `MEDRAG_DEVELOPER`). To run a teammate's spec yourself,
  copy it into your folder; to use their results, reference their experiment.
- References to experiments: `name` (yours), `owner/name`, optionally `@revision` (default: latest), e.g.
  `dev2/chunk-384@2`.

### 5.2 Top level

| Key | Required | Meaning |
| --- | --- | --- |
| `name` | yes | `[a-z0-9][a-z0-9_-]*` |
| `description` | no | free text |
| `tags` | no | list of strings |
| `base` | no | experiment reference: inherit its whole resolved spec (§5.5) |
| `dataset` | yes, unless inherited | list of book slugs, e.g. `[pato-1, full]` |
| `parse`, `chunking`, `embedding`, `sparse_index`, `dense_index` | see below | artifact stages |
| `retrieval`, `reranking` | `retrieval` yes, unless inherited | config stages |
| `evaluation` | no | what `medrag run` evaluates on (not part of the lock) |

### 5.3 Filling a stage

Artifact stages take exactly one of:

| Form | Meaning | Obtained as |
| --- | --- | --- |
| `{build: {…params…}}` | this recipe; reuse an artifact with the same fingerprint, else build | `cached` or `built` |
| `{use: <artifact-id>}` | exactly this artifact (for `parse`: `{use: {<slug>: <parse-id>, …}}`) | `referenced` |
| `{from: <experiment>}` | exactly the artifact that experiment's revision used for this stage | `referenced` |
| `{recipe_from: <experiment>}` | that experiment's recipe for this stage, applied to this experiment's upstream | `cached` or `built` |
| `null` | no such stage (e.g. `embedding: null` for keyword-only search) | – |

Config stages (`retrieval`, `reranking`) take their parameters directly, or `{from: <experiment>}`.

### 5.4 Stage parameters and defaults

Defaults reproduce the pipeline as of Phase 0.

| Stage | Parameter | Default | Notes |
| --- | --- | --- | --- |
| `dataset` | entries | – | slug, or `slug@<document-version-id prefix>` when a book has several versions |
| `parse` | `ocr` | `false` | the PDFs already carry an OCR text layer |
| | `heading_hierarchy` | `true` | |
| | `heading_max_level` | `4` | |
| `chunking` | `cleaning` | `true` | run `clean_document` (on a copy of the parse) |
| | `drop_front_matter` | `true` | |
| | `tokenizer` | `BAAI/bge-m3` | chunk sizes are measured in this model's tokens |
| | `max_tokens` | `512` | |
| | `merge_peers` | `true` | |
| | `lead_ins` | `true` | `attach_lead_ins` |
| | `embed_text` | `headings+text` | or `text` |
| `embedding` | `model` | `BAAI/bge-m3` | |
| | `revision` | locally cached revision | the resolved commit hash is recorded and becomes part of the embedding set |
| | `text_field` | `embed_text` | |
| | `doc_prefix`, `query_prefix` | `""`, `""` | e.g. `"passage: "`, `"query: "` for multilingual-e5 |
| | `normalize` | `true` | |
| | `dtype` | `auto` | float16 on GPU, float32 on CPU; vectors are stored as float32 |
| | `max_seq_length` | `1024` | |
| | `batch_size` | `16` | |
| `sparse_index` | `tokenizer` | `unicode61 remove_diacritics 2` | |
| | `text_field` | `text` | |
| `dense_index` | `type` | `Flat` | Phase 5; until then dense search is exact over the embedding set |
| `retrieval` | `mode` | `hybrid` | `vector`, `keyword`, `hybrid` |
| | `top_k` | `5` | |
| | `candidates` | `30` | per retriever, before fusion |
| | `rrf_k` | `60` | |
| | `expand_window` | `1` | neighbouring chunks added to each hit |
| | `stopwords` | `mk-v1` | a named list in code; the full list goes into the config, so editing it creates a new config |
| | `prefix` | `false` | keyword search on word stems |
| `reranking` | `enabled` | `false` | when enabled: `model` (`BAAI/bge-reranker-v2-m3`), `revision`, `top_n` |
| `evaluation` | `eval_set` | – | path, e.g. `eval/datasets/qa_v1.jsonl` |
| | `ks` | `[1, 5, 10]` | |
| | `hit_rule` | `page_overlap` | §8 |
| | `restrict_to_question_book` | `false` | search only the question's book |

### 5.5 Inheritance (`base`)

1. Start from the base revision's `resolved_spec` (defaults already filled in).
2. For each stage in the child spec:
   - `null` removes the stage;
   - `build` over a base `build` deep-merges the parameters;
   - any other form replaces the base's form entirely.
3. `dataset` and `evaluation` replace the base's if present.
4. Fill defaults, validate.

Because the child inherits *recipes*, changing an upstream stage rebuilds downstream stages on the new upstream
artifacts. Unchanged stages are reused through the fingerprint cache. An inherited `use`/`from` pin that no
longer fits the new upstream is a validation error (§7), never silently dropped.

The base must have been run (it needs a revision). Its revision is recorded in `base_revision_id`.

### 5.6 Examples

`experiments/dev1/baseline.yaml`: the current pipeline, written out (defaults shown for clarity):

```yaml
name: baseline
description: Pipeline as of Phase 0
dataset: [pato-1, full]

parse:        {build: {ocr: false, heading_max_level: 4}}
chunking:     {build: {max_tokens: 512, merge_peers: true, lead_ins: true, embed_text: headings+text}}
embedding:    {build: {model: BAAI/bge-m3, dtype: auto, normalize: true}}
sparse_index: {build: {tokenizer: unicode61 remove_diacritics 2}}
retrieval:    {mode: hybrid, top_k: 5, candidates: 30, rrf_k: 60, expand_window: 1, stopwords: mk-v1}
reranking:    {enabled: false}
evaluation:   {eval_set: eval/datasets/qa_v1.jsonl, ks: [1, 5, 10]}
```

A component experiment: one change, everything else inherited:

```yaml
name: chunk-384
base: baseline
chunking: {build: {max_tokens: 384}}
```

Keyword search only, on the baseline's artifacts:

```yaml
name: keyword-only
base: baseline
embedding: null
retrieval: {mode: keyword}
```

The plan's grid "embedding A1/A2 × dense/hybrid" is four files of this shape:

```yaml
name: e5-dense                         # e5-hybrid: same without the retrieval line
base: baseline
embedding: {build: {model: intfloat/multilingual-e5-large, doc_prefix: "passage: ", query_prefix: "query: "}}
retrieval: {mode: vector}
```

A composed (system) experiment:

```yaml
name: combined-q1
base: baseline
chunking:  {from: chunk-384}           # that exact chunk set
embedding: {recipe_from: e5-dense}     # e5's recipe, rebuilt on chunk-384's chunks
retrieval: {from: rerank-test}
reranking: {from: rerank-test}
```

`embedding: {from: e5-dense}` would be rejected here: that embedding set was built on the baseline's chunk set,
not chunk-384's, and the error message suggests `recipe_from`.

## 6. Resolution and the lock

`medrag plan <name>` (changes nothing) and `medrag run <name>` (Phase 4):

1. **Load** the spec, check its file name and owner, apply `base` (§5.5), fill defaults, validate the types.
2. **Resolve the stages in order**: parse → chunking → embedding, sparse index → dense index → retrieval,
   reranking. For each stage:
   - `use`: the artifact must exist and have the right type.
   - `from`: take the source revision's artifact for that stage.
   - `build` / `recipe_from` / inherited `build`: compute the recipe fingerprint from the resolved parents and
     look it up. Found: *cached*. Not found: *to build*. Everything downstream of a to-build artifact is also to
     build, since its parent is new. It may still be reused if the new artifact turns out identical to an
     existing one.
3. **Validate** (§7). Any failure stops here with a message naming the stage and the fix.
4. **Plan output**: per stage, reused / built / referenced and from where. Parses and embeddings show an
   estimated duration, so an expensive build is visible before it starts.
5. **Run only**: build the missing artifacts (each in its own transaction, so a failure keeps everything built
   so far for the next attempt). Then compute `lock_hash` = SHA-256 of
   `{chunk_set, embedding_set, sparse_index, dense_index, retrieval_config, rerank_config}`. Reuse the
   experiment's revision with that lock hash, or insert revision *n + 1* with its `experiment_stages`, in one
   transaction. Finally run the evaluation (§8).

`kind` is derived: `component` if the spec has a base and takes no stage from another experiment, otherwise
`system`.

What `medrag show dev1/combined-q1` will print, from the lock:

```
dev1/combined-q1  revision 1  system  (base dev1/baseline@1)
  dataset       pato-1, full
  parse         base          cached       parse 81c2…, parse 0d9e…
  chunking      from          referenced   chunk_set 3f1c…           ← dev1/chunk-384@1
  embedding     recipe_from   built        embedding_set a92e…       ← recipe of dev1/e5-dense@1
  sparse_index  base          built        sparse_index 77d0…
  retrieval     from          referenced   retrieval_config 51be…    ← dev1/rerank-test@1
  reranking     from          referenced   rerank_config 0aa4…       ← dev1/rerank-test@1
```

## 7. Validation rules

The database enforces what can be expressed as keys and constraints: those rules hold no matter which code
writes. The application checks the rest before writing, with readable messages.

| # | Rule | Database | Application (phase) |
| --- | --- | --- | --- |
| V1 | Per-type rows belong to an artifact of that type | `(id, type)` foreign keys | – |
| V2 | One parse per book in a chunk set, of that book | PK + composite FK on `chunk_set_documents` | – |
| V3 | Every book of the dataset has a parse in the chunk set | – | count check (4) |
| V4 | A chunk's book belongs to its chunk set | composite FK on `chunks` | – |
| V5 | Every vector maps to a chunk of the embedding set's own chunk set | composite FKs on `embedding_rows` | – |
| V6 | Every chunk has exactly one vector | unique `(embedding set, chunk)` | count check (4) |
| V7 | A revision's embedding set, sparse index and dense index all sit on its chunk set / embedding set | composite FKs on `experiment_revisions` | same check earlier, with a message suggesting `recipe_from` (4) |
| V8 | A pipeline can search at all | `CHECK` on `experiment_revisions` | – |
| V9 | The retrieval mode has what it needs (vector → embedding set, keyword → sparse index, hybrid → both) | – | (4) |
| V10 | The query encoder matches the embedding set: model, revision, prefixes, normalization; never by dimension alone | – | (4) |
| V11 | The spec's dataset equals the chunk set's books | – | (4) |
| V12 | The evaluation set's books are in the dataset | – | (4) |
| V13 | Every gold quote is found on its gold pages | – | warning at registration (4) |
| V14 | Artifact files match their recorded SHA-256 | – | on load (3), never rebuilt silently |
| V15 | A FAISS index's manifest matches its embedding set (order, count, dims, model) | – | on load (5) |
| V16 | Results only for questions of the run's evaluation set | composite FKs on `eval_results` | – |
| V17 | Artifacts, revisions and finished runs never change | triggers | – |
| V18 | `production.db` is never written by ordinary work | read-only connection + `db_meta.role` | role check on open (3) |
| V19 | Comparisons only between runs on the same evaluation set | – | (4/6) |

## 8. Evaluation

- **Registering a question file**: books resolve to document versions; the gold quote is checked against the
  pages of the book's parse (V13: a warning, since OCR can garble a quote); the content hash gives the
  evaluation set's ID.
- **A hit**: a retrieved passage (after neighbour expansion) whose document version is the question's and whose
  page range overlaps the gold pages.
- **Metrics** (over answerable questions):
  - `hit@k`: share of questions with a hit in the top k;
  - `recall@k`: share of gold pages covered by the top k, averaged;
  - `mrr`: mean of 1 / rank of the first hit;
  - latency percentiles.
  Unanswerable questions are kept for the refusal checks once generation exists.
- **Per-question results** are stored, so `medrag compare` can show which questions an experiment gained or lost.

## 9. Migrations

Implemented in Phase 3 in `medrag/storage/database.py`.

- Files: `NNNN_name.sql` (portable) plus optional `NNNN_name.sqlite.sql` (SQLite-only), applied in order, numbered
  without gaps. A misnamed `.sql` file in the folder is an error, not silently skipped. Each migration runs in one
  transaction (statements are executed one by one: `executescript()` would commit early); its checksum, computed
  with line endings normalized, is recorded in `schema_migrations`.
- Every open **refuses** a database whose applied migrations were edited since (checksum mismatch), a database
  newer than the code, and a database with pending migrations (with the command to run).
- **Backup before migrating**: the runner copies the database with SQLite's backup API to
  `data/backups/<name>-before-<NNNN>-<UTC timestamp>.db`, never overwriting an earlier backup. For SQLite this is
  the practical form of "reversible". A failed migration is rolled back and its error names the backup.
- `medrag db init` creates a missing database under a temporary name and renames it into place when complete;
  an existing database is only checked, never modified (it reports pending migrations instead of applying them).
- `workspace.db` is migrated by `medrag db migrate`. `production.db` is only migrated by an explicit, approved
  `medrag db migrate --production`, since ordinary commands open it read-only.
- A migration may add tables, columns and indexes. It must never rewrite artifact content, because content
  hashes would no longer match.

## 10. Dependencies

| Phase | Adds | Why |
| --- | --- | --- |
| 3 | `pypdfium2` (explicit; already installed as a docling dependency, same version) | page counts of imported PDFs. Everything else is in the standard library (`sqlite3`, `uuid`, `hashlib`, `json`); git is called if present |
| 4 | `pyyaml`, `pydantic` (explicit; pydantic is currently only an indirect dependency of docling) | reading and validating specs with clear error messages |
| 5 | `faiss-cpu` | dense indexes; about 1,000 vectors need no GPU index |
| 7 | `psycopg` | PostgreSQL |

## 11. Design check

Before review, the migration files were applied to an in-memory SQLite database (SQLite 3.50.4, the version in
the project's Python). A small lineage was built with real IDs: 2 books, 2 chunk sets, an embedding set,
2 sparse indexes, a config, an experiment with a revision, and an evaluation run. Then every rule was attacked.
**30 of 30 checks passed.** Rejected as intended:

- per-type row pointing at an artifact of another type;
- vector mapped to a chunk of another chunk set, or claiming another chunk set;
- chunk of a book not in its chunk set; chunk set using another book's parse; two parses of one book;
- the same content registered under a second ID;
- deleting a document version that is still used; a second `db_meta` row;
- a revision whose embedding set or sparse index belongs to another chunk set; a revision that cannot search;
  the same lock recorded twice; a `from` stage without its source;
- updating a chunk, an artifact, a revision, an experiment's name, a finished run or `db_meta`; adding a metric
  to a finished run;
- a result for a question of another evaluation set; a finished run without an end time;
- any write through a read-only connection.

Accepted as intended: a keyword-only revision, editing an experiment's description, reading `db_meta` read-only.
The lineage query returned an embedding set's ancestors (chunk set, parses, document versions). A contentless
FTS5 index of one chunk set found exactly that chunk set's matching chunks.

Not checked yet: the portable SQL on a real PostgreSQL server (Phase 7).

## 12. Open points for later phases

- **Importing finished evaluation runs** (Phase 6/7) must insert a run as `running`, add its results and then
  finish it, because of the "only while running" triggers. Or the import gets its own migration-level exception.
  To decide when importing is built.
- **Locating PDFs by hash** (implemented in Phase 3: `artifacts/documents.py: locate_pdf`): `medrag import-pdf`
  hashes the file and copies it into `data/pdfs/` if it is elsewhere. Commands that need the PDF scan `data/pdfs/`
  for the matching hash (comparing sizes first) and fail with a clear message if it is missing;
  `medrag db status --verify` reports missing PDFs.
- **Deleting artifacts** and cleaning up unused files: a later command.
- **Team size (D12)** does not affect the schema: owners are free-text developer names.

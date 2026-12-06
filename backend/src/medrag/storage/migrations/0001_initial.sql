-- Migration 0001: initial schema of workspace.db and production.db (both get the same schema; db_meta.role
-- says which one a file is).
--
-- Applied by the migration runner (backend/src/medrag/storage/database.py, `medrag db init` / `medrag db migrate`).
-- Reference documentation: docs/data-model.md.
--
-- NEVER EDIT THIS FILE once a database has been created from it: its checksum is recorded in every database, and
-- an edited migration stops every command. Changes go into a new migration (0002_...).
--
-- This file uses only SQL that SQLite and PostgreSQL both accept. SQLite-only parts (immutability
-- triggers) are in 0001_initial.sqlite.sql. The runner creates schema_migrations itself.
--
-- Conventions
--   ids         TEXT, lowercase canonical UUID. Artifacts: UUIDv5 of type + content hash (D13);
--               experiments, revisions' history and runs: see each table.
--   hashes      TEXT, lowercase hex SHA-256.
--   timestamps  TEXT, UTC ISO 8601 ending in 'Z', set by the application.
--   json        TEXT, canonical JSON written by the application (sorted keys, UTF-8).
--   booleans    INTEGER 0/1.
--
-- Rule that makes imports conflict-free: artifact tables (artifacts and the per-type tables below) hold only
-- columns determined by the artifact's content. Everything about how, when and by whom it was built goes to
-- artifact_builds. Two databases holding the same artifact ID therefore hold identical artifact rows.


-- ============================================================================ metadata

CREATE TABLE db_meta (
    singleton   INTEGER PRIMARY KEY CHECK (singleton = 1),   -- exactly one row
    role        TEXT NOT NULL CHECK (role IN ('workspace', 'production')),
    created_at  TEXT NOT NULL,
    created_by  TEXT NOT NULL                                  -- developer who initialized the file
);


-- ============================================================================ corpus

-- A logical book. Its ID comes from its slug, so two developers who register the same slug get the same ID.
CREATE TABLE documents (
    id          TEXT PRIMARY KEY,                 -- uuid5('document:' || slug)
    slug        TEXT NOT NULL UNIQUE,             -- 'pato-1'; used in experiment specs
    title       TEXT,
    language    TEXT NOT NULL DEFAULT 'mk',
    created_at  TEXT NOT NULL,
    created_by  TEXT NOT NULL
);


-- ============================================================================ artifacts (common part)

CREATE TABLE artifacts (
    id            TEXT PRIMARY KEY,               -- uuid5(type || ':' || content_hash)
    type          TEXT NOT NULL CHECK (type IN (
                      'document_version', 'parse', 'chunk_set', 'embedding_set', 'sparse_index',
                      'dense_index', 'retrieval_config', 'rerank_config', 'eval_set')),
    content_hash  TEXT NOT NULL,                  -- covers the content and the parent artifact IDs
    UNIQUE (type, content_hash),
    UNIQUE (id, type)                             -- target for the per-type tables' (id, type) foreign keys
);

-- How an artifact was produced. One row per build; a second build that yields the same artifact (another
-- developer, another day) adds a row: evidence that the artifact is reproducible.
CREATE TABLE artifact_builds (
    id                  TEXT PRIMARY KEY,         -- random uuid4
    artifact_id         TEXT NOT NULL REFERENCES artifacts (id),
    recipe              TEXT NOT NULL,            -- JSON: step, step version, parameters with defaults filled in
    recipe_fingerprint  TEXT NOT NULL,            -- sha256 of recipe + parent IDs + step source hashes + library versions
    provenance          TEXT NOT NULL,            -- JSON: git commit, uncommitted changes, python, libraries,
                                                  --       device, model revision, duration
    created_at          TEXT NOT NULL,
    created_by          TEXT NOT NULL
);
CREATE INDEX artifact_builds_by_fingerprint ON artifact_builds (recipe_fingerprint);
CREATE INDEX artifact_builds_by_artifact ON artifact_builds (artifact_id);

-- Files that belong to an artifact, under the data directory. Managed files are content-addressed:
-- artifacts/<type>/<artifact id>.<ext>, written once, read-only, re-hashed when loaded.
CREATE TABLE artifact_files (
    artifact_id  TEXT NOT NULL REFERENCES artifacts (id),
    name         TEXT NOT NULL,                   -- 'docling_json', 'vectors', 'faiss', 'manifest'
    path         TEXT NOT NULL,                   -- relative to the data directory, '/' separators
    sha256       TEXT NOT NULL,
    bytes        INTEGER NOT NULL CHECK (bytes >= 0),
    PRIMARY KEY (artifact_id, name)
);


-- ============================================================================ artifact types
-- Each per-type table repeats the type in a constant column, so the (id, type) foreign key guarantees that an
-- embedding_sets row can only belong to an artifact of type 'embedding_set', and so on.

-- One exact PDF file. Located on disk by its hash (file names differ between machines, so they are not stored
-- here; the name used at import is in artifact_builds.recipe).
CREATE TABLE document_versions (
    id           TEXT PRIMARY KEY,
    type         TEXT NOT NULL DEFAULT 'document_version' CHECK (type = 'document_version'),
    document_id  TEXT NOT NULL REFERENCES documents (id),
    sha256       TEXT NOT NULL UNIQUE,            -- of the PDF bytes
    bytes        INTEGER NOT NULL CHECK (bytes > 0),
    n_pages      INTEGER NOT NULL CHECK (n_pages > 0),
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);

-- Raw Docling output for one document version (no cleaning). File: 'docling_json'.
CREATE TABLE parses (
    id                   TEXT PRIMARY KEY,
    type                 TEXT NOT NULL DEFAULT 'parse' CHECK (type = 'parse'),
    document_version_id  TEXT NOT NULL REFERENCES document_versions (id),
    UNIQUE (id, document_version_id),
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);
CREATE INDEX parses_by_document_version ON parses (document_version_id);

-- Cleaned and chunked text of a set of document versions (the experiment's dataset, D16).
CREATE TABLE chunk_sets (
    id           TEXT PRIMARY KEY,
    type         TEXT NOT NULL DEFAULT 'chunk_set' CHECK (type = 'chunk_set'),
    n_documents  INTEGER NOT NULL CHECK (n_documents > 0),
    n_chunks     INTEGER NOT NULL CHECK (n_chunks > 0),
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);

-- The dataset of a chunk set: which document versions, in which order, from which parse (exactly one each).
CREATE TABLE chunk_set_documents (
    chunk_set_id         TEXT NOT NULL REFERENCES chunk_sets (id),
    document_version_id  TEXT NOT NULL,
    position             INTEGER NOT NULL CHECK (position >= 0),
    parse_id             TEXT NOT NULL,
    PRIMARY KEY (chunk_set_id, document_version_id),             -- one parse per document version
    UNIQUE (chunk_set_id, position),
    FOREIGN KEY (parse_id, document_version_id) REFERENCES parses (id, document_version_id)
);
CREATE INDEX chunk_set_documents_by_parse ON chunk_set_documents (parse_id);

-- Part of a chunk set (not an artifact of its own). The id is stable and unique across chunk sets.
CREATE TABLE chunks (
    id                   TEXT PRIMARY KEY,        -- uuid5('chunk:' || chunk_set_id || ':' || document_version_id || ':' || chunk_index)
    chunk_set_id         TEXT NOT NULL REFERENCES chunk_sets (id),
    ordinal              INTEGER NOT NULL CHECK (ordinal >= 0),        -- position in the whole chunk set
    document_version_id  TEXT NOT NULL,
    chunk_index          INTEGER NOT NULL CHECK (chunk_index >= 0),    -- position within its document
    headings             TEXT NOT NULL,           -- JSON array, outermost first
    page_start           INTEGER CHECK (page_start IS NULL OR page_start >= 1),   -- PDF page numbers
    page_end             INTEGER CHECK (page_end IS NULL OR page_end >= 1),
    text                 TEXT NOT NULL,           -- shown to the user / given to the LLM
    embed_text           TEXT NOT NULL,           -- what the embedding model sees
    n_tokens             INTEGER NOT NULL CHECK (n_tokens > 0),
    UNIQUE (chunk_set_id, ordinal),
    UNIQUE (chunk_set_id, document_version_id, chunk_index),        -- also serves neighbour expansion
    UNIQUE (chunk_set_id, id),                                      -- target for (chunk_set_id, chunk_id) keys
    FOREIGN KEY (chunk_set_id, document_version_id)
        REFERENCES chunk_set_documents (chunk_set_id, document_version_id),
    CHECK (page_start IS NULL OR page_end IS NULL OR page_start <= page_end)
);

-- One vector per chunk of exactly one chunk set. File: 'vectors' (.npy, float32, row = embedding_rows.position).
CREATE TABLE embedding_sets (
    id              TEXT PRIMARY KEY,
    type            TEXT NOT NULL DEFAULT 'embedding_set' CHECK (type = 'embedding_set'),
    chunk_set_id    TEXT NOT NULL REFERENCES chunk_sets (id),
    model           TEXT NOT NULL,                -- 'BAAI/bge-m3'
    model_revision  TEXT NOT NULL,                -- Hugging Face commit hash
    dims            INTEGER NOT NULL CHECK (dims > 0),
    normalized      INTEGER NOT NULL CHECK (normalized IN (0, 1)),
    text_field      TEXT NOT NULL CHECK (text_field IN ('embed_text', 'text')),
    doc_prefix      TEXT NOT NULL DEFAULT '',     -- prepended to every chunk before embedding
    query_prefix    TEXT NOT NULL DEFAULT '',     -- the query encoder must prepend this (compatibility contract)
    n_vectors       INTEGER NOT NULL CHECK (n_vectors > 0),
    UNIQUE (id, chunk_set_id),
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);
CREATE INDEX embedding_sets_by_chunk_set ON embedding_sets (chunk_set_id);

-- Explicit vector-position -> chunk mapping. The composite keys guarantee that every vector maps to a chunk of
-- the very chunk set the embedding set was built from.
CREATE TABLE embedding_rows (
    embedding_set_id  TEXT NOT NULL,
    position          INTEGER NOT NULL CHECK (position >= 0),
    chunk_set_id      TEXT NOT NULL,
    chunk_id          TEXT NOT NULL,
    PRIMARY KEY (embedding_set_id, position),
    UNIQUE (embedding_set_id, chunk_id),
    FOREIGN KEY (embedding_set_id, chunk_set_id) REFERENCES embedding_sets (id, chunk_set_id),
    FOREIGN KEY (chunk_set_id, chunk_id) REFERENCES chunks (chunk_set_id, id)
);

-- BM25 index over one chunk set (D5, D20). The index itself is a contentless FTS5 table named
-- fts_<id without hyphens> (rowid = chunks.ordinal) in workspace.db: SQLite-only, derived, built explicitly,
-- never copied between databases.
CREATE TABLE sparse_indexes (
    id            TEXT PRIMARY KEY,
    type          TEXT NOT NULL DEFAULT 'sparse_index' CHECK (type = 'sparse_index'),
    chunk_set_id  TEXT NOT NULL REFERENCES chunk_sets (id),
    tokenizer     TEXT NOT NULL,                  -- FTS5 tokenizer, e.g. 'unicode61 remove_diacritics 2'
    text_field    TEXT NOT NULL CHECK (text_field IN ('text', 'embed_text')),
    UNIQUE (id, chunk_set_id),
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);
CREATE INDEX sparse_indexes_by_chunk_set ON sparse_indexes (chunk_set_id);

-- FAISS index over one embedding set (Phase 5). Files: 'faiss' and 'manifest'.
CREATE TABLE dense_indexes (
    id                TEXT PRIMARY KEY,
    type              TEXT NOT NULL DEFAULT 'dense_index' CHECK (type = 'dense_index'),
    embedding_set_id  TEXT NOT NULL REFERENCES embedding_sets (id),
    index_type        TEXT NOT NULL,              -- FAISS factory string, e.g. 'Flat'
    metric            TEXT NOT NULL CHECK (metric IN ('inner_product', 'l2')),
    n_vectors         INTEGER NOT NULL CHECK (n_vectors > 0),
    UNIQUE (id, embedding_set_id),
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);
CREATE INDEX dense_indexes_by_embedding_set ON dense_indexes (embedding_set_id);

-- Configs: no parents; the ID comes from the parameters, so equal settings are one config everywhere.
CREATE TABLE retrieval_configs (
    id      TEXT PRIMARY KEY,
    type    TEXT NOT NULL DEFAULT 'retrieval_config' CHECK (type = 'retrieval_config'),
    mode    TEXT NOT NULL CHECK (mode IN ('vector', 'keyword', 'hybrid')),
    top_k   INTEGER NOT NULL CHECK (top_k > 0),
    params  TEXT NOT NULL,      -- JSON: candidates, rrf_k, expand_window, prefix, stopwords (the full word list)
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);

CREATE TABLE rerank_configs (
    id              TEXT PRIMARY KEY,
    type            TEXT NOT NULL DEFAULT 'rerank_config' CHECK (type = 'rerank_config'),
    model           TEXT NOT NULL,
    model_revision  TEXT NOT NULL,
    params          TEXT NOT NULL,              -- JSON: top_n, ...
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);

-- A question file, registered by content: editing the file creates a new evaluation set.
CREATE TABLE eval_sets (
    id           TEXT PRIMARY KEY,
    type         TEXT NOT NULL DEFAULT 'eval_set' CHECK (type = 'eval_set'),
    n_questions  INTEGER NOT NULL CHECK (n_questions > 0),
    FOREIGN KEY (id, type) REFERENCES artifacts (id, type)
);

CREATE TABLE eval_questions (
    id                   TEXT PRIMARY KEY,        -- uuid5('eval_question:' || eval_set_id || ':' || qid)
    eval_set_id          TEXT NOT NULL REFERENCES eval_sets (id),
    qid                  TEXT NOT NULL,           -- 'q001'
    question             TEXT NOT NULL,
    document_version_id  TEXT REFERENCES document_versions (id),
    gold_pages           TEXT NOT NULL,           -- JSON array of PDF page numbers (as the PDF viewer shows them)
    gold_quote           TEXT,
    answer               TEXT,
    question_type        TEXT,                    -- 'fact', 'list', 'definition', ...
    answerable           INTEGER NOT NULL CHECK (answerable IN (0, 1)),
    UNIQUE (eval_set_id, qid),
    UNIQUE (eval_set_id, id),                     -- target for eval_results' composite key
    CHECK (answerable = 0 OR document_version_id IS NOT NULL)
);


-- ============================================================================ lineage

-- Every parent -> child link between artifacts, derived from the typed foreign keys above (lineage is stored
-- once, in those keys). Ancestors/descendants are a recursive query over this view.
CREATE VIEW artifact_edges (parent_id, child_id, relation) AS
    SELECT document_version_id, id, 'document_version' FROM parses
    UNION ALL
    SELECT parse_id, chunk_set_id, 'parse' FROM chunk_set_documents
    UNION ALL
    SELECT chunk_set_id, id, 'chunk_set' FROM embedding_sets
    UNION ALL
    SELECT chunk_set_id, id, 'chunk_set' FROM sparse_indexes
    UNION ALL
    SELECT embedding_set_id, id, 'embedding_set' FROM dense_indexes
    UNION ALL
    SELECT DISTINCT document_version_id, eval_set_id, 'document_version'
    FROM eval_questions WHERE document_version_id IS NOT NULL;


-- ============================================================================ experiments

-- Identity and mutable metadata of an experiment. One per spec file experiments/<owner>/<name>.yaml.
CREATE TABLE experiments (
    id           TEXT PRIMARY KEY,                -- random uuid4
    owner        TEXT NOT NULL,                   -- developer (MEDRAG_DEVELOPER)
    name         TEXT NOT NULL,
    description  TEXT NOT NULL DEFAULT '',
    tags         TEXT NOT NULL DEFAULT '[]',      -- JSON array
    status       TEXT NOT NULL DEFAULT 'draft'
                 CHECK (status IN ('draft', 'completed', 'failed', 'archived')),
    last_error   TEXT,
    created_at   TEXT NOT NULL,
    updated_at   TEXT NOT NULL,
    UNIQUE (owner, name)
);

-- The lock: one immutable, fully resolved pipeline of an experiment. A changed lock is a new revision.
-- The composite foreign keys make the database itself reject a lineage-inconsistent pipeline, e.g. an
-- embedding set built on a different chunk set than the one the revision uses.
CREATE TABLE experiment_revisions (
    id                   TEXT PRIMARY KEY,        -- uuid5('revision:' || experiment_id || ':' || lock_hash)
    experiment_id        TEXT NOT NULL REFERENCES experiments (id),
    revision             INTEGER NOT NULL CHECK (revision >= 1),
    lock_hash            TEXT NOT NULL,           -- sha256 of the component IDs below
    kind                 TEXT NOT NULL CHECK (kind IN ('component', 'system')),
    base_revision_id     TEXT REFERENCES experiment_revisions (id),
    spec_yaml            TEXT NOT NULL,           -- the spec file as written
    resolved_spec        TEXT NOT NULL,           -- JSON: spec after inheriting from base, defaults filled in
    chunk_set_id         TEXT NOT NULL REFERENCES chunk_sets (id),
    embedding_set_id     TEXT,
    sparse_index_id      TEXT,
    dense_index_id       TEXT,
    retrieval_config_id  TEXT NOT NULL REFERENCES retrieval_configs (id),
    rerank_config_id     TEXT REFERENCES rerank_configs (id),
    provenance           TEXT NOT NULL,           -- JSON: git commit and uncommitted changes at resolution
    created_at           TEXT NOT NULL,
    created_by           TEXT NOT NULL,
    UNIQUE (experiment_id, revision),
    UNIQUE (experiment_id, lock_hash),
    FOREIGN KEY (embedding_set_id, chunk_set_id) REFERENCES embedding_sets (id, chunk_set_id),
    FOREIGN KEY (sparse_index_id, chunk_set_id) REFERENCES sparse_indexes (id, chunk_set_id),
    FOREIGN KEY (dense_index_id, embedding_set_id) REFERENCES dense_indexes (id, embedding_set_id),
    CHECK (dense_index_id IS NULL OR embedding_set_id IS NOT NULL),
    CHECK (embedding_set_id IS NOT NULL OR sparse_index_id IS NOT NULL)
);

-- Provenance of every stage of a revision: where its spec came from and how its artifact was obtained.
CREATE TABLE experiment_stages (
    revision_id         TEXT NOT NULL REFERENCES experiment_revisions (id),
    stage               TEXT NOT NULL CHECK (stage IN (
                            'parse', 'chunking', 'embedding', 'sparse_index', 'dense_index',
                            'retrieval', 'reranking')),
    spec_source         TEXT NOT NULL CHECK (spec_source IN ('own', 'base', 'from', 'recipe_from', 'use')),
    source_revision_id  TEXT REFERENCES experiment_revisions (id),
    obtained            TEXT NOT NULL CHECK (obtained IN ('built', 'cached', 'referenced')),
    PRIMARY KEY (revision_id, stage),
    CHECK ((spec_source IN ('base', 'from', 'recipe_from')) = (source_revision_id IS NOT NULL))
);


-- ============================================================================ evaluation

CREATE TABLE eval_runs (
    id           TEXT PRIMARY KEY,                -- random uuid4
    revision_id  TEXT NOT NULL REFERENCES experiment_revisions (id),
    eval_set_id  TEXT NOT NULL REFERENCES eval_sets (id),
    params       TEXT NOT NULL,                   -- JSON: ks, hit rule ('page_overlap'), restrict to question's book
    status       TEXT NOT NULL CHECK (status IN ('running', 'completed', 'failed')),
    error        TEXT,
    provenance   TEXT NOT NULL,                   -- JSON: git commit, uncommitted changes, device, libraries
    started_at   TEXT NOT NULL,
    finished_at  TEXT,
    created_by   TEXT NOT NULL,
    UNIQUE (id, eval_set_id),
    CHECK ((status = 'running') = (finished_at IS NULL))
);
CREATE INDEX eval_runs_by_revision ON eval_runs (revision_id);

-- Long format: a new metric needs no schema change.
CREATE TABLE eval_metrics (
    run_id  TEXT NOT NULL REFERENCES eval_runs (id),
    metric  TEXT NOT NULL,                        -- 'hit@5', 'recall@10', 'mrr', 'latency_ms_p50', ...
    value   DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (run_id, metric)
);

-- Per question, so two experiments can be compared question by question.
CREATE TABLE eval_results (
    run_id          TEXT NOT NULL,
    eval_set_id     TEXT NOT NULL,
    question_id     TEXT NOT NULL,
    first_hit_rank  INTEGER CHECK (first_hit_rank IS NULL OR first_hit_rank >= 1),
    retrieved       TEXT NOT NULL,                -- JSON: ranked passages (document version, chunk IDs, pages, score)
    latency_ms      DOUBLE PRECISION,
    PRIMARY KEY (run_id, question_id),
    FOREIGN KEY (run_id, eval_set_id) REFERENCES eval_runs (id, eval_set_id),
    FOREIGN KEY (eval_set_id, question_id) REFERENCES eval_questions (eval_set_id, id)
);

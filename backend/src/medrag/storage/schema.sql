-- SQLite schema for MedRAG. Applied by database/db.py on every connect; every statement is idempotent.
-- Needs the sqlite-vec extension loaded (vec0 table) and FTS5 (built into Python's sqlite3).

CREATE TABLE IF NOT EXISTS documents (
    id          INTEGER PRIMARY KEY,
    source      TEXT NOT NULL UNIQUE,           -- "full.pdf"
    title       TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);

-- One row per line of <stem>.chunks.jsonl.
CREATE TABLE IF NOT EXISTS chunks (
    id           INTEGER PRIMARY KEY,
    document_id  INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index  INTEGER NOT NULL,              -- order in the book; used to fetch neighbours
    headings     TEXT NOT NULL DEFAULT '[]',    -- JSON array, e.g. ["Поглавје 1. ...", "Анемии"]
    page_start   INTEGER,
    page_end     INTEGER,
    text         TEXT NOT NULL,                 -- shown to the user / given to the LLM
    embed_text   TEXT NOT NULL,                 -- headings + text; what was embedded
    n_tokens     INTEGER,
    model        TEXT NOT NULL DEFAULT 'BAAI/bge-m3',
    UNIQUE (document_id, chunk_index)
);

-- Vectors, keyed by chunks.id (rowid). Brute-force cosine KNN: fast enough for tens of thousands of
-- chunks. document_id is a metadata column so a search can be limited to one book.
CREATE VIRTUAL TABLE IF NOT EXISTS vec_chunks USING vec0(
    embedding    float[1024] distance_metric=cosine,   -- BAAI/bge-m3
    document_id  integer
);

-- Full-text search over chunks.text (BM25 via bm25()). unicode61 handles Cyrillic; no stemming,
-- like Postgres' 'simple' config.
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_fts USING fts5(
    text, content='chunks', content_rowid='id', tokenize='unicode61 remove_diacritics 2'
);

-- Trigram index for substring / fuzzy matches on OCR-damaged words (replaces pg_trgm).
CREATE VIRTUAL TABLE IF NOT EXISTS chunks_trgm USING fts5(
    text, content='chunks', content_rowid='id', tokenize='trigram'
);

-- Keep the search tables in sync with chunks (also fires for ON DELETE CASCADE from documents).
CREATE TRIGGER IF NOT EXISTS chunks_ai AFTER INSERT ON chunks BEGIN
    INSERT INTO chunks_fts (rowid, text) VALUES (new.id, new.text);
    INSERT INTO chunks_trgm (rowid, text) VALUES (new.id, new.text);
END;

CREATE TRIGGER IF NOT EXISTS chunks_ad AFTER DELETE ON chunks BEGIN
    INSERT INTO chunks_fts (chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO chunks_trgm (chunks_trgm, rowid, text) VALUES ('delete', old.id, old.text);
    DELETE FROM vec_chunks WHERE rowid = old.id;
END;

CREATE TRIGGER IF NOT EXISTS chunks_au AFTER UPDATE OF text ON chunks BEGIN
    INSERT INTO chunks_fts (chunks_fts, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO chunks_fts (rowid, text) VALUES (new.id, new.text);
    INSERT INTO chunks_trgm (chunks_trgm, rowid, text) VALUES ('delete', old.id, old.text);
    INSERT INTO chunks_trgm (rowid, text) VALUES (new.id, new.text);
END;

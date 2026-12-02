-- Runs once, when the rag_postgres_data volume is first created (docker-entrypoint-initdb.d).
-- To re-run it: docker compose down -v && docker compose up -d   (this DELETES all data).

CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

CREATE TABLE IF NOT EXISTS documents (
    id          serial PRIMARY KEY,
    source      text NOT NULL UNIQUE,          -- "full.pdf"
    title       text,
    created_at  timestamptz NOT NULL DEFAULT now()
);

-- One row per line of <stem>.chunks.jsonl.
CREATE TABLE IF NOT EXISTS chunks (
    id           bigserial PRIMARY KEY,
    document_id  int  NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
    chunk_index  int  NOT NULL,                -- order in the book; used to fetch neighbours
    headings     text[] NOT NULL DEFAULT '{}',
    page_start   int,
    page_end     int,
    text         text NOT NULL,                -- shown to the user / given to the LLM
    embed_text   text NOT NULL,                -- headings + text; what was embedded
    n_tokens     int,
    embedding    vector(1024),                 -- BAAI/bge-m3
    model        text NOT NULL DEFAULT 'BAAI/bge-m3',
    tsv          tsvector GENERATED ALWAYS AS (to_tsvector('simple', text)) STORED,
    UNIQUE (document_id, chunk_index)
);

CREATE INDEX IF NOT EXISTS chunks_embedding_hnsw ON chunks USING hnsw (embedding vector_cosine_ops);
CREATE INDEX IF NOT EXISTS chunks_tsv_gin       ON chunks USING gin (tsv);
CREATE INDEX IF NOT EXISTS chunks_text_trgm     ON chunks USING gin (text gin_trgm_ops);

-- Context expansion: given the ids of retrieved chunks (best first), return each hit together with
-- its neighbours (chunk_index +/- win) as one passage. Overlapping or adjacent windows are merged,
-- so two hits next to each other come back as a single passage instead of duplicated text.
-- Passages are ordered by the rank of the best hit they contain.
--
--   SELECT * FROM expand_hits(ARRAY[412, 87, 413]);        -- win = 1
--   SELECT * FROM expand_hits(ARRAY[412, 87, 413], 2);
CREATE OR REPLACE FUNCTION expand_hits(hit_ids bigint[], win int DEFAULT 1)
RETURNS TABLE (
    rank         int,       -- 1 = contains the best hit
    document_id  int,
    first_index  int,
    last_index   int,
    page_start   int,
    page_end     int,
    headings     text[],    -- headings of the first chunk in the passage
    text         text
)
LANGUAGE sql STABLE AS $$
    WITH hits AS (
        SELECT c.document_id, c.chunk_index, array_position(hit_ids, c.id) AS hit_rank
        FROM chunks c
        WHERE c.id = ANY (hit_ids)
    ),
    wanted AS (
        -- every chunk inside some hit's window; keep the best rank of any hit it belongs to
        SELECT c.document_id, c.chunk_index, c.page_start, c.page_end, c.headings, c.text,
               min(h.hit_rank) AS hit_rank
        FROM chunks c
        JOIN hits h
          ON c.document_id = h.document_id
         AND c.chunk_index BETWEEN h.chunk_index - win AND h.chunk_index + win
        GROUP BY c.id
    ),
    islands AS (
        -- consecutive chunk_index values share the same grp (gaps-and-islands)
        SELECT w.*,
               w.chunk_index - row_number() OVER (PARTITION BY w.document_id ORDER BY w.chunk_index) AS grp
        FROM wanted w
    ),
    labelled AS (
        SELECT i.*,
               first_value(i.headings) OVER (PARTITION BY i.document_id, i.grp ORDER BY i.chunk_index) AS passage_headings
        FROM islands i
    )
    SELECT (row_number() OVER (ORDER BY min(l.hit_rank)))::int,
           l.document_id,
           min(l.chunk_index),
           max(l.chunk_index),
           min(l.page_start),
           max(l.page_end),
           l.passage_headings,
           string_agg(l.text, E'\n\n' ORDER BY l.chunk_index)
    FROM labelled l
    GROUP BY l.document_id, l.grp, l.passage_headings
    ORDER BY min(l.hit_rank);
$$;

"""SQLite access for MedRAG: connection, transactions, vector / keyword / hybrid search, context expansion.

The database is one file, data/medrag.db by default (override with the MEDRAG_DB env var).
"""

import json
import os
import re
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

import numpy as np
import sqlite_vec

DATABASE_DIR = Path(__file__).resolve().parent
SCHEMA = DATABASE_DIR / "schema.sql"
DEFAULT_DB = DATABASE_DIR.parents[3] / "data" / "medrag.db"  # <repo>/data/medrag.db


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    """Open the database, load sqlite-vec and apply the (idempotent) schema."""
    path = Path(path or os.getenv("MEDRAG_DB") or DEFAULT_DB)
    # autocommit: transactions only where `with transaction(conn)` says so
    conn = sqlite3.connect(path, isolation_level=None)
    conn.enable_load_extension(True)
    sqlite_vec.load(conn)
    conn.enable_load_extension(False)
    conn.execute("PRAGMA foreign_keys = ON")  # needed for ON DELETE CASCADE
    conn.execute("PRAGMA journal_mode = WAL")  # readers don't block the writer
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    return conn


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    conn.execute("COMMIT")


def to_blob(vector: np.ndarray) -> bytes:
    """float32 bytes, the format vec0 stores and MATCH expects."""
    return np.asarray(vector, dtype=np.float32).tobytes()


def vector_search(
    conn: sqlite3.Connection, query_vector: np.ndarray, k: int = 5, document_id: int | None = None
) -> list[tuple[int, float]]:
    """(chunk id, cosine distance) of the k nearest chunks, closest first; optionally within one book."""
    sql = "SELECT rowid, distance FROM vec_chunks WHERE embedding MATCH ? AND k = ?"
    params: list = [to_blob(query_vector), k]
    if document_id is not None:
        sql += " AND document_id = ?"
        params.append(document_id)
    return conn.execute(sql + " ORDER BY distance", params).fetchall()


# Words that carry no meaning for retrieval; BM25 down-weights common words anyway, this just keeps
# them from pulling in candidates on their own.
STOPWORDS = set("""
а би без бидејќи го ги да до е за и или исто кај како каде каква какви каков кое кога кои кој
која колку ли меѓу на нема но од околу ова ове овие она оние па по под пред при се си со сите
сум та таа тие тоа тој треба ту што зошто ќе ја ни нè не ним му им
""".split())


def fts_query(question: str, prefix: bool = False) -> str:
    """Turn a free-text question into a safe FTS5 query: words OR-ed together, each quoted.

    Default: whole words only ("анемија" matches анемија, not анемии).
    prefix=True: FTS5 has no Macedonian stemmer, so words of 6+ letters lose their last 3 letters and
    match as a prefix ("анем"* matches анемија, анемии, анемичен ...). Catches inflections, less precise.
    """
    terms = []
    for word in re.findall(r"\w+", question.lower()):
        if word in STOPWORDS or len(word) < 2:
            continue
        if prefix and len(word) >= 6:
            terms.append(f'"{word[: max(4, len(word) - 3)]}"*')
        else:
            terms.append(f'"{word}"')
    return " OR ".join(dict.fromkeys(terms))  # dedupe, keep order


def keyword_search(
    conn: sqlite3.Connection,
    question: str,
    k: int = 30,
    document_id: int | None = None,
    prefix: bool = False,
) -> list[tuple[int, float]]:
    """(chunk id, bm25 score) of the k best keyword matches, best first. Lower bm25 = better."""
    query = fts_query(question, prefix)
    if not query:
        return []
    sql = """
        SELECT f.rowid, bm25(chunks_fts) AS score
        FROM chunks_fts f JOIN chunks c ON c.id = f.rowid
        WHERE chunks_fts MATCH ?
    """
    params: list = [query]
    if document_id is not None:
        sql += " AND c.document_id = ?"
        params.append(document_id)
    return conn.execute(sql + " ORDER BY score LIMIT ?", [*params, k]).fetchall()


def rrf(*rankings: list[int], k: int = 60) -> list[tuple[int, float]]:
    """Reciprocal Rank Fusion: score = sum of 1 / (k + rank) over every ranking an id appears in.

    Uses only ranks, so the vector distances and bm25 scores never have to be compared directly.
    """
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(ranking, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    return sorted(scores.items(), key=lambda kv: kv[1], reverse=True)


def hybrid_search(
    conn: sqlite3.Connection,
    question: str,
    query_vector: np.ndarray,
    k: int = 5,
    candidates: int = 30,
    document_id: int | None = None,
    prefix: bool = False,
) -> list[tuple[int, float]]:
    """Vector top-`candidates` + BM25 top-`candidates`, fused with RRF. Returns (chunk id, rrf score)."""
    dense = [i for i, _ in vector_search(conn, query_vector, candidates, document_id)]
    sparse = [i for i, _ in keyword_search(conn, question, candidates, document_id, prefix)]
    return rrf(dense, sparse)[:k]


# Every chunk inside some hit's window (chunk_index +/- win), with the best rank of any hit it belongs
# to. Consecutive chunk_index values share the same grp (gaps-and-islands), so overlapping or adjacent
# windows merge into one passage instead of returning duplicated text.
_EXPAND_SQL = """
WITH hits AS (
    SELECT c.document_id, c.chunk_index, CAST(j.key AS INTEGER) + 1 AS hit_rank
    FROM json_each(:hit_ids) j
    JOIN chunks c ON c.id = j.value
),
wanted AS (
    SELECT c.document_id, c.chunk_index, c.page_start, c.page_end, c.headings, c.text,
           min(h.hit_rank) AS hit_rank
    FROM chunks c
    JOIN hits h
      ON c.document_id = h.document_id
     AND c.chunk_index BETWEEN h.chunk_index - :win AND h.chunk_index + :win
    GROUP BY c.id
),
islands AS (
    SELECT w.*,
           w.chunk_index - row_number() OVER (PARTITION BY w.document_id ORDER BY w.chunk_index) AS grp
    FROM wanted w
)
SELECT row_number() OVER (ORDER BY min(i.hit_rank)) AS rank,
       i.document_id,
       min(i.chunk_index)  AS first_index,
       max(i.chunk_index)  AS last_index,
       min(i.page_start)   AS page_start,
       max(i.page_end)     AS page_end,
       (SELECT f.headings FROM islands f
         WHERE f.document_id = i.document_id AND f.grp = i.grp
         ORDER BY f.chunk_index LIMIT 1) AS headings,
       group_concat(i.text, char(10) || char(10) ORDER BY i.chunk_index) AS text
FROM islands i
GROUP BY i.document_id, i.grp
ORDER BY min(i.hit_rank)
"""


def expand_hits(conn: sqlite3.Connection, hit_ids: list[int], win: int = 1) -> list[dict]:
    """Each retrieved chunk (ids best first) joined with its neighbours as one passage.

    Returns dicts with rank (1 = contains the best hit), document_id, first_index, last_index,
    page_start, page_end, headings (of the passage's first chunk) and text, ordered by rank.
    Neighbours can cross into the next section.
    """
    cur = conn.execute(_EXPAND_SQL, {"hit_ids": json.dumps(list(hit_ids)), "win": win})
    columns = [d[0] for d in cur.description]
    passages = [dict(zip(columns, row)) for row in cur]
    for p in passages:
        p["headings"] = json.loads(p["headings"])
    return passages

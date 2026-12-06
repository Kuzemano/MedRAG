"""Embed <name>.chunks.jsonl files with bge-m3 and load them into SQLite (<data dir>/medrag.db).

usage:
    python -m medrag.embedding.encoder                                   # every <data dir>/parsed/*.chunks.jsonl
    python -m medrag.embedding.encoder ../data/parsed/full.chunks.jsonl
    python -m medrag.embedding.encoder --query "Кои се причините за анемија?"   # test search, embeds nothing
    python -m medrag.embedding.encoder --query "..." --mode vector              # or keyword; default hybrid
    python -m medrag.embedding.encoder --query "..." --k 8                      # number of hits
    python -m medrag.embedding.encoder --query "..." --book all                 # default: only full.pdf
    python -m medrag.embedding.encoder --query "..." --prefix                   # keyword: stems, not whole words

Re-running is safe: each document's old chunks are replaced in one transaction.
The same model must be used for the chunks and for the questions (see `search`).
Paths and device come from medrag.config (MEDRAG_DATA_DIR, MEDRAG_DB, MEDRAG_DEVICE).
"""

import argparse
import json
import sqlite3
import sys
import time
from pathlib import Path

import numpy as np
from sentence_transformers import SentenceTransformer

from medrag.config import load_settings, resolve_device
from medrag.storage.db import (
    connect,
    expand_hits,
    hybrid_search,
    keyword_search,
    to_blob,
    transaction,
    vector_search,
)

DEFAULT_BOOK = "full.pdf"  # --query searches only this book unless --book says otherwise

MODEL_NAME = "BAAI/bge-m3"
EMBED_DIM = 1024  # must match `embedding float[1024]` in storage/schema.sql
MAX_SEQ_LENGTH = 1024  # chunks are <= ~550 tokens; anything longer would be truncated


def load_model(device: str | None = None) -> SentenceTransformer:
    """device: auto | cpu | cuda | mps; None = MEDRAG_DEVICE from the environment (default auto)."""
    device = resolve_device(device or load_settings().device)
    model = SentenceTransformer(MODEL_NAME, device=device)
    if device == "cuda":
        model.half()  # fp16: half the memory, faster, same retrieval quality
    model.max_seq_length = MAX_SEQ_LENGTH
    dim = model.get_embedding_dimension()
    if dim != EMBED_DIM:
        raise ValueError(f"{MODEL_NAME} outputs {dim} dims but the schema expects {EMBED_DIM}")
    print(f"Loaded {MODEL_NAME} on {device}")
    return model


def embed(model: SentenceTransformer, texts: list[str], batch_size: int = 16) -> np.ndarray:
    # Normalised vectors; vec_chunks uses cosine distance.
    vectors = model.encode(
        texts,
        batch_size=batch_size,
        normalize_embeddings=True,
        convert_to_numpy=True,
        show_progress_bar=len(texts) > 1,
    )
    return vectors.astype(np.float32)


def load_chunks(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return [json.loads(line) for line in f if line.strip()]


def store(conn: sqlite3.Connection, source: str, chunks: list[dict], vectors: np.ndarray) -> int:
    """Replace all chunks of `source` with the new ones, in one transaction."""
    with transaction(conn):
        document_id = conn.execute(
            """
            INSERT INTO documents (source) VALUES (?)
            ON CONFLICT (source) DO UPDATE SET source = excluded.source
            RETURNING id
            """,
            (source,),
        ).fetchone()[0]
        # triggers also remove the old rows from vec_chunks / chunks_fts / chunks_trgm
        conn.execute("DELETE FROM chunks WHERE document_id = ?", (document_id,))
        for c, vector in zip(chunks, vectors, strict=True):  # a count mismatch is an error, never a silent drop
            chunk_id = conn.execute(
                """
                INSERT INTO chunks (document_id, chunk_index, headings, page_start, page_end,
                                    text, embed_text, n_tokens, model)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                RETURNING id
                """,
                (
                    document_id,
                    c["chunk_index"],
                    json.dumps(c["headings"], ensure_ascii=False),
                    c["page_start"],
                    c["page_end"],
                    c["text"],
                    c["embed_text"],
                    c["n_tokens"],
                    MODEL_NAME,
                ),
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO vec_chunks (rowid, embedding, document_id) VALUES (?, ?, ?)",
                (chunk_id, to_blob(vector), document_id),
            )
    return document_id


def document_id_for(conn: sqlite3.Connection, source: str) -> int:
    row = conn.execute("SELECT id FROM documents WHERE source = ?", (source,)).fetchone()
    if row is None:
        books = [r[0] for r in conn.execute("SELECT source FROM documents ORDER BY source")]
        raise SystemExit(f"Book {source!r} is not in the database. Available: {', '.join(books) or 'none'}")
    return row[0]


def search(
    conn: sqlite3.Connection,
    model: SentenceTransformer | None,
    question: str,
    k: int = 5,
    mode: str = "hybrid",
    document_id: int | None = None,
    prefix: bool = False,
) -> list[dict]:
    """Retrieve the top-k chunks, then expand each with its neighbours. Reranking comes later.

    mode: "hybrid" (vector + BM25, fused with RRF), "vector" or "keyword".
    document_id: search only this book (None = all books).
    prefix: keyword side matches word stems instead of whole words (see db.fts_query).
    """
    if mode == "keyword":
        hits = keyword_search(conn, question, k, document_id, prefix)
    else:
        query_vector = embed(model, [question])[0]  # bge-m3 needs no query prefix
        if mode == "vector":
            hits = vector_search(conn, query_vector, k, document_id)
        else:
            hits = hybrid_search(conn, question, query_vector, k, document_id=document_id, prefix=prefix)
    return expand_hits(conn, [chunk_id for chunk_id, _score in hits])


def main() -> None:
    # Windows encodes redirected output as cp1252, which cannot print Cyrillic (help text, search results).
    sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path, help="chunks.jsonl files (default: all in data/parsed)")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--query", help="run a test search instead of embedding")
    parser.add_argument("--mode", choices=["hybrid", "vector", "keyword"], default="hybrid",
                        help="search method for --query (default: hybrid)")
    parser.add_argument("--k", type=int, default=5, help="number of hits for --query (default: 5)")
    parser.add_argument("--book", default=DEFAULT_BOOK,
                        help=f"search only this book (default: {DEFAULT_BOOK}); 'all' = every book")
    parser.add_argument("--prefix", action="store_true",
                        help="keyword search matches word stems (анемија -> анем*) instead of whole words")
    args = parser.parse_args()

    conn = connect()
    try:
        if args.query:
            document_id = None if args.book == "all" else document_id_for(conn, args.book)
            # keyword-only search needs no model, so skip loading it
            model = None if args.mode == "keyword" else load_model()
            for p in search(conn, model, args.query, args.k, args.mode, document_id, args.prefix):
                print(f"\n#{p['rank']}  pages {p['page_start']}-{p['page_end']}  {' > '.join(p['headings'][-2:])}")
                print(p["text"][:500] + ("..." if len(p["text"]) > 500 else ""))
            return

        parsed_dir = load_settings().parsed_dir
        files = args.files or sorted(parsed_dir.glob("*.chunks.jsonl"))
        if not files:
            raise SystemExit(f"No *.chunks.jsonl files in {parsed_dir}. Run `python -m medrag.ingestion.parser` first.")

        model = load_model()
        for path in files:
            chunks = load_chunks(path)
            source = chunks[0]["source"]
            t0 = time.perf_counter()
            vectors = embed(model, [c["embed_text"] for c in chunks], args.batch_size)
            document_id = store(conn, source, chunks, vectors)
            print(f"{source}: {len(chunks)} chunks embedded and stored "
                  f"(document_id={document_id}, {time.perf_counter() - t0:.1f}s)")

        conn.execute("ANALYZE")
        total = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        print(f"chunks table now has {total} rows")
    finally:
        conn.close()


if __name__ == "__main__":
    main()

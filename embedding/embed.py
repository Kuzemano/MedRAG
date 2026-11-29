"""Embed <name>.chunks.jsonl files with bge-m3 and load them into Postgres.

usage:
    python embedding/embed.py                                   # every example_pdfs/parsed/*.chunks.jsonl
    python embedding/embed.py example_pdfs/parsed/full.chunks.jsonl
    python embedding/embed.py --query "Кои се причините за анемија?"   # test search, embeds nothing

Re-running is safe: each document's old chunks are replaced in one transaction.
The same model must be used for the chunks and for the questions (see `search`).
"""

import argparse
import json
import os
import time
from pathlib import Path

import numpy as np
import psycopg
import torch
from dotenv import load_dotenv
from pgvector.psycopg import register_vector
from sentence_transformers import SentenceTransformer

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = ROOT / "database" / "init" / "01_schema.sql"
DEFAULT_INPUT = ROOT / "example_pdfs" / "parsed"

MODEL_NAME = "BAAI/bge-m3"
EMBED_DIM = 1024  # must match `embedding vector(1024)` in 01_schema.sql
MAX_SEQ_LENGTH = 1024  # chunks are <= ~550 tokens; anything longer would be truncated


def connect() -> psycopg.Connection:
    load_dotenv(ROOT / "database" / ".env")  # same variables docker-compose uses
    conn = psycopg.connect(
        host=os.getenv("POSTGRES_HOST", "localhost"),
        port=os.getenv("POSTGRES_PORT", "5432"),
        dbname=os.environ["POSTGRES_DB"],
        user=os.environ["POSTGRES_USER"],
        password=os.environ["POSTGRES_PASSWORD"],
        autocommit=True,  # explicit `with conn.transaction()` blocks where atomicity matters
    )
    # The init script only runs automatically on a fresh volume; it is idempotent, so apply it here.
    conn.execute(SCHEMA.read_text(encoding="utf-8"))
    register_vector(conn)  # after the schema, so the `vector` type exists
    return conn


def load_model() -> SentenceTransformer:
    device = "cuda" if torch.cuda.is_available() else "cpu"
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
    # Normalised vectors -> cosine distance (<=>) is the right operator, matching the HNSW index.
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


def store(conn: psycopg.Connection, source: str, chunks: list[dict], vectors: np.ndarray) -> int:
    """Replace all chunks of `source` with the new ones, in one transaction."""
    with conn.transaction():
        document_id = conn.execute(
            """
            INSERT INTO documents (source) VALUES (%s)
            ON CONFLICT (source) DO UPDATE SET source = EXCLUDED.source
            RETURNING id
            """,
            (source,),
        ).fetchone()[0]
        conn.execute("DELETE FROM chunks WHERE document_id = %s", (document_id,))
        with conn.cursor() as cur:
            cur.executemany(
                """
                INSERT INTO chunks (document_id, chunk_index, headings, page_start, page_end,
                                    text, embed_text, n_tokens, embedding, model)
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                """,
                [
                    (
                        document_id,
                        c["chunk_index"],
                        c["headings"],
                        c["page_start"],
                        c["page_end"],
                        c["text"],
                        c["embed_text"],
                        c["n_tokens"],
                        vector,
                        MODEL_NAME,
                    )
                    for c, vector in zip(chunks, vectors)
                ],
            )
    return document_id


def search(conn: psycopg.Connection, model: SentenceTransformer, question: str, k: int = 5) -> list[tuple]:
    """Vector search only, then neighbour expansion. Hybrid search + reranking come later."""
    query_vector = embed(model, [question])[0]  # bge-m3 needs no query prefix
    hit_ids = [
        row[0]
        for row in conn.execute(
            "SELECT id FROM chunks ORDER BY embedding <=> %s LIMIT %s", (query_vector, k)
        )
    ]
    return conn.execute(
        "SELECT rank, page_start, page_end, headings, text FROM expand_hits(%s::bigint[])", (hit_ids,)
    ).fetchall()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("files", nargs="*", type=Path, help="chunks.jsonl files (default: all in example_pdfs/parsed)")
    parser.add_argument("--batch-size", type=int, default=16)
    parser.add_argument("--query", help="run a test search instead of embedding")
    args = parser.parse_args()

    model = load_model()
    with connect() as conn:
        if args.query:
            for rank, page_start, page_end, headings, text in search(conn, model, args.query):
                print(f"\n#{rank}  pages {page_start}-{page_end}  {' > '.join(headings[-2:])}")
                print(text[:500] + ("..." if len(text) > 500 else ""))
            return

        files = args.files or sorted(DEFAULT_INPUT.glob("*.chunks.jsonl"))
        if not files:
            raise SystemExit(f"No *.chunks.jsonl files in {DEFAULT_INPUT}. Run parsing/pdf_parser.py first.")

        for path in files:
            chunks = load_chunks(path)
            source = chunks[0]["source"]
            t0 = time.perf_counter()
            vectors = embed(model, [c["embed_text"] for c in chunks], args.batch_size)
            document_id = store(conn, source, chunks, vectors)
            print(f"{source}: {len(chunks)} chunks embedded and stored "
                  f"(document_id={document_id}, {time.perf_counter() - t0:.1f}s)")

        conn.execute("ANALYZE chunks")
        total = conn.execute("SELECT count(*) FROM chunks").fetchone()[0]
        print(f"chunks table now has {total} rows")


if __name__ == "__main__":
    main()

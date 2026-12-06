"""Characterization tests for the current SQLite storage and search (medrag.storage.db + encoder.store).

They pin down today's behaviour so that the Phase 3 storage redesign can be checked against it.
Vectors are one-hot, so nearest neighbours are known exactly without loading the embedding model.
"""

import numpy as np
import pytest

from medrag.embedding.encoder import EMBED_DIM, store
from medrag.storage.db import connect, expand_hits, fts_query, hybrid_search, keyword_search, rrf, vector_search

TEXTS = [
    "Анемијата е намалување на хемоглобинот во крвта.",
    "Причини за анемија се крвавење и недостаток на железо.",
    "Хипертензијата е зголемен крвен притисок.",
    "Леукемијата е малигно заболување на крвните клетки.",
    "Тромбоцитите учествуваат во згрутчувањето.",
    "Плазмата е течниот дел од крвта.",
]


def one_hot(i: int) -> np.ndarray:
    v = np.zeros(EMBED_DIM, dtype=np.float32)
    v[i] = 1.0
    return v


def chunk_records(texts, source="book.pdf"):
    return [
        {
            "source": source,
            "chunk_index": i,
            "headings": ["Поглавје 1. Крв"],
            "page_start": i + 1,
            "page_end": i + 1,
            "text": text,
            "embed_text": f"Поглавје 1. Крв\n{text}",
            "n_tokens": 10,
        }
        for i, text in enumerate(texts)
    ]


@pytest.fixture
def conn():
    connection = connect()  # MEDRAG_DB points into tmp_path (see conftest.py)
    yield connection
    connection.close()


@pytest.fixture
def book(conn):
    """Store TEXTS as book.pdf; returns (document_id, chunk ids in chunk_index order)."""
    document_id = store(conn, "book.pdf", chunk_records(TEXTS), np.stack([one_hot(i) for i in range(len(TEXTS))]))
    rows = conn.execute("SELECT id FROM chunks WHERE document_id = ? ORDER BY chunk_index", (document_id,))
    return document_id, [r[0] for r in rows]


def test_connect_creates_schema_and_is_idempotent(conn, book, isolated_environment):
    tables = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type IN ('table', 'trigger')")}
    assert {"documents", "chunks", "vec_chunks", "chunks_fts", "chunks_trgm", "chunks_ai", "chunks_ad"} <= tables

    again = connect()  # re-applying the schema must not touch existing rows
    try:
        assert again.execute("SELECT count(*) FROM chunks").fetchone()[0] == len(TEXTS)
    finally:
        again.close()
    assert (isolated_environment / "test.db").exists()


class TestKeywordSearch:
    def test_whole_word_match_by_default(self, conn, book):
        _, ids = book
        assert [i for i, _ in keyword_search(conn, "анемија")] == [ids[1]]  # not "Анемијата"

    def test_prefix_mode_matches_inflections(self, conn, book):
        _, ids = book
        assert {i for i, _ in keyword_search(conn, "анемија", prefix=True)} == {ids[0], ids[1]}

    def test_stopword_only_question_returns_nothing(self, conn, book):
        # Note: "во" is NOT in db.STOPWORDS (yet); adding it changes retrieval, so it needs an evaluated experiment.
        assert keyword_search(conn, "и на за") == []

    def test_document_filter(self, conn, book):
        store(conn, "other.pdf", chunk_records(["Причини за анемија во друга книга."], "other.pdf"), one_hot(0)[None])
        document_id, ids = book
        assert len(keyword_search(conn, "анемија")) == 2
        assert [i for i, _ in keyword_search(conn, "анемија", document_id=document_id)] == [ids[1]]


def test_vector_search_returns_exact_nearest_chunk(conn, book):
    _, ids = book
    hits = vector_search(conn, one_hot(2), k=3)
    assert hits[0][0] == ids[2]
    assert hits[0][1] == pytest.approx(0.0, abs=1e-6)


def test_hybrid_search_fuses_dense_and_keyword_rankings(conn, book):
    _, ids = book
    # dense ranks chunk 0 first; keyword finds only chunk 1. Chunk 1 is in both lists, so RRF puts it first.
    hits = hybrid_search(conn, "анемија", one_hot(0), k=2)
    assert [i for i, _ in hits] == [ids[1], ids[0]]


class TestExpandHits:
    def test_hit_is_joined_with_its_neighbours(self, conn, book):
        _, ids = book
        [passage] = expand_hits(conn, [ids[2]], win=1)
        assert (passage["first_index"], passage["last_index"]) == (1, 3)
        assert (passage["page_start"], passage["page_end"]) == (2, 4)
        assert passage["text"] == "\n\n".join(TEXTS[1:4])
        assert passage["headings"] == ["Поглавје 1. Крв"]

    def test_adjacent_windows_merge_into_one_passage(self, conn, book):
        _, ids = book
        [passage] = expand_hits(conn, [ids[0], ids[3]], win=1)  # windows 0-1 and 2-4 touch
        assert (passage["first_index"], passage["last_index"]) == (0, 4)

    def test_separate_windows_stay_separate_and_keep_hit_order(self, conn, book):
        _, ids = book
        passages = expand_hits(conn, [ids[5], ids[0]], win=1)
        assert [(p["rank"], p["first_index"], p["last_index"]) for p in passages] == [(1, 4, 5), (2, 0, 1)]


def test_storing_a_document_again_replaces_its_chunks_everywhere(conn, book):
    """Current behaviour (re-embedding overwrites). Phase 3 replaces this with immutable chunk sets."""
    document_id, _ = book
    assert store(conn, "book.pdf", chunk_records(TEXTS[:2]), np.stack([one_hot(0), one_hot(1)])) == document_id
    assert conn.execute("SELECT count(*) FROM chunks").fetchone()[0] == 2
    assert conn.execute("SELECT count(*) FROM vec_chunks").fetchone()[0] == 2
    assert keyword_search(conn, "Хипертензијата") == []  # the triggers removed the old text from FTS


class TestQueryHelpers:
    def test_fts_query_quotes_words_and_drops_stopwords_and_duplicates(self):
        assert fts_query("Кои се причините за анемија и анемија?") == '"причините" OR "анемија"'

    def test_fts_query_prefix_mode_trims_long_words(self):
        assert fts_query("анемија крв", prefix=True) == '"анем"* OR "крв"'

    def test_rrf_rewards_items_found_by_several_rankings(self):
        fused = rrf([1, 2, 3], [3, 1])
        assert [item for item, _ in fused] == [1, 3, 2]
        assert fused[0][1] == pytest.approx(1 / 61 + 1 / 62)

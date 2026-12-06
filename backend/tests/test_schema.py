"""What the database itself enforces (data-model §7, rules V1-V17): referential integrity, lineage and
immutability. These hold no matter which code writes, so they are tested with plain SQL against a workspace
created by the real migration runner.

This is the Phase 2 design check (data-model §11), kept as a permanent regression suite.
"""

import sqlite3
from types import SimpleNamespace

import pytest

from medrag.artifacts.identity import (
    artifact_id,
    canonical_json,
    chunk_id,
    content_hash,
    document_id,
    new_event_id,
    question_id,
    revision_id,
    sha256_json,
    sha256_text,
)
from medrag.storage.database import transaction
from medrag.storage.repositories import ArtifactRepository

TS = "2026-12-06T10:00:00.000000Z"
TEXTS = ["Анемијата е намалување на хемоглобинот", "Причини за анемија се крвавење", "Хипертензија"]
REVISION_SQL = (
    "INSERT INTO experiment_revisions (id, experiment_id, revision, lock_hash, kind, spec_yaml, resolved_spec, "
    "chunk_set_id, embedding_set_id, sparse_index_id, retrieval_config_id, provenance, created_at, created_by) "
    "VALUES (?, ?, ?, ?, 'system', 'name: baseline', '{}', ?, ?, ?, ?, '{}', ?, 'tester')"
)


def add_artifact(conn, artifact_type, parents, content):
    hash_ = content_hash(artifact_type, parents, content)
    artifact, _ = ArtifactRepository(conn).register(artifact_type, hash_)
    ArtifactRepository(conn).add_build(artifact.id, {"step": artifact_type}, sha256_text(artifact_type), {}, "tester")
    return artifact.id


@pytest.fixture
def lineage(workspace):
    """A small valid lineage: 2 books, 2 chunk sets, an embedding set, 2 sparse indexes, a retrieval config,
    2 evaluation sets, an experiment with a revision, and a completed evaluation run."""
    c = workspace
    w = SimpleNamespace(conn=c, docs={}, dv={}, parse={})
    with transaction(c):
        for slug in ("pato-1", "full"):
            w.docs[slug] = document_id(slug)
            c.execute("INSERT INTO documents (id, slug, created_at, created_by) VALUES (?, ?, ?, 'tester')",
                      (w.docs[slug], slug, TS))
            pdf = sha256_text(slug + " pdf bytes")
            w.dv[slug] = add_artifact(c, "document_version", {}, {"pdf_sha256": pdf})
            c.execute("INSERT INTO document_versions (id, document_id, sha256, bytes, n_pages) "
                      "VALUES (?, ?, ?, 1000, 100)", (w.dv[slug], w.docs[slug], pdf))
            w.parse[slug] = add_artifact(c, "parse", {"document_version": w.dv[slug]},
                                         {"docling_json_sha256": sha256_text(slug)})
            c.execute("INSERT INTO parses (id, document_version_id) VALUES (?, ?)", (w.parse[slug], w.dv[slug]))

        def add_chunk_set(slugs, n_per_doc, tag):
            cs = add_artifact(c, "chunk_set", {"parses": [w.parse[s] for s in slugs]}, {"chunks": tag})
            c.execute("INSERT INTO chunk_sets (id, n_documents, n_chunks) VALUES (?, ?, ?)",
                      (cs, len(slugs), n_per_doc * len(slugs)))
            ids, ordinal = [], 0
            for position, slug in enumerate(slugs):
                c.execute("INSERT INTO chunk_set_documents VALUES (?, ?, ?, ?)",
                          (cs, w.dv[slug], position, w.parse[slug]))
                for i in range(n_per_doc):
                    cid = chunk_id(cs, w.dv[slug], i)
                    text = TEXTS[i % 3]
                    c.execute("INSERT INTO chunks VALUES (?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, 10)",
                              (cid, cs, ordinal, w.dv[slug], i, i + 1, i + 1, text, text))
                    ids.append(cid)
                    ordinal += 1
            return cs, ids

        w.cs1, w.cs1_chunks = add_chunk_set(["pato-1", "full"], 3, "A")
        w.cs2, w.cs2_chunks = add_chunk_set(["pato-1"], 2, "B")
        w.es1 = add_artifact(c, "embedding_set", {"chunk_set": w.cs1}, {"vectors": "x"})
        c.execute("INSERT INTO embedding_sets (id, chunk_set_id, model, model_revision, dims, normalized, text_field, "
                  "n_vectors) VALUES (?, ?, 'BAAI/bge-m3', 'abc123', 1024, 1, 'embed_text', 6)", (w.es1, w.cs1))
        for position, cid in enumerate(w.cs1_chunks):
            c.execute("INSERT INTO embedding_rows VALUES (?, ?, ?, ?)", (w.es1, position, w.cs1, cid))
        w.sparse = {}
        for cs in (w.cs1, w.cs2):
            w.sparse[cs] = add_artifact(c, "sparse_index", {"chunk_set": cs}, {"tokenizer": "unicode61"})
            c.execute("INSERT INTO sparse_indexes (id, chunk_set_id, tokenizer, text_field) "
                      "VALUES (?, ?, 'unicode61 remove_diacritics 2', 'text')", (w.sparse[cs], cs))
        params = {"candidates": 30, "rrf_k": 60, "expand_window": 1}
        w.rc = add_artifact(c, "retrieval_config", {}, {"mode": "hybrid", "top_k": 5, **params})
        c.execute("INSERT INTO retrieval_configs (id, mode, top_k, params) VALUES (?, 'hybrid', 5, ?)",
                  (w.rc, canonical_json(params)))
        w.ev = {}
        for tag in ("v1", "v2"):
            w.ev[tag] = add_artifact(c, "eval_set", {}, {"questions": tag})
            c.execute("INSERT INTO eval_sets (id, n_questions) VALUES (?, 1)", (w.ev[tag],))
        w.q1 = question_id(w.ev["v1"], "q001")
        w.q_other = question_id(w.ev["v2"], "q001")
        c.execute("INSERT INTO eval_questions (id, eval_set_id, qid, question, document_version_id, gold_pages, "
                  "answerable) VALUES (?, ?, 'q001', 'Кои се причините за анемија?', ?, '[2]', 1)",
                  (w.q1, w.ev["v1"], w.dv["pato-1"]))
        c.execute("INSERT INTO eval_questions (id, eval_set_id, qid, question, gold_pages, answerable) "
                  "VALUES (?, ?, 'q001', 'Неодговорливо?', '[]', 0)", (w.q_other, w.ev["v2"]))
        w.exp = new_event_id()
        c.execute("INSERT INTO experiments (id, owner, name, created_at, updated_at) "
                  "VALUES (?, 'tester', 'baseline', ?, ?)", (w.exp, TS, TS))
        lock = sha256_json(
            {"chunk_set": w.cs1, "embedding_set": w.es1, "sparse_index": w.sparse[w.cs1], "retrieval": w.rc}
        )
        w.rev = revision_id(w.exp, lock)
        c.execute(REVISION_SQL, (w.rev, w.exp, 1, lock, w.cs1, w.es1, w.sparse[w.cs1], w.rc, TS))
        for stage in ("parse", "chunking", "embedding", "sparse_index", "retrieval"):
            c.execute("INSERT INTO experiment_stages VALUES (?, ?, 'own', NULL, 'built')", (w.rev, stage))
        w.run = new_event_id()
        c.execute("INSERT INTO eval_runs (id, revision_id, eval_set_id, params, status, provenance, started_at, "
                  "created_by) VALUES (?, ?, ?, '{}', 'running', '{}', ?, 'tester')", (w.run, w.rev, w.ev["v1"], TS))
        c.execute("INSERT INTO eval_metrics VALUES (?, 'hit@5', 1.0)", (w.run,))
        c.execute("INSERT INTO eval_results (run_id, eval_set_id, question_id, first_hit_rank, retrieved) "
                  "VALUES (?, ?, ?, 1, '[]')", (w.run, w.ev["v1"], w.q1))
        c.execute("UPDATE eval_runs SET status = 'completed', finished_at = ? WHERE id = ?", (TS, w.run))
    return w


def rejects(conn, sql, params, message):
    with pytest.raises(sqlite3.Error) as caught:
        conn.execute(sql, params)
    assert message.lower() in str(caught.value).lower()


def other_lock():
    return sha256_text("another lock")


# --------------------------------------------------------------------------- referential integrity and lineage


class TestReferentialIntegrity:
    def test_per_type_row_must_belong_to_an_artifact_of_that_type(self, lineage):  # V1
        rejects(lineage.conn, "INSERT INTO parses (id, document_version_id) VALUES (?, ?)",
                (lineage.cs1, lineage.dv["pato-1"]), "FOREIGN KEY")

    def test_vector_cannot_map_to_a_chunk_of_another_chunk_set(self, lineage):  # V5
        rejects(lineage.conn, "INSERT INTO embedding_rows VALUES (?, 99, ?, ?)",
                (lineage.es1, lineage.cs1, lineage.cs2_chunks[0]), "FOREIGN KEY")

    def test_vector_cannot_claim_another_chunk_set_than_its_embedding_set(self, lineage):  # V5
        rejects(lineage.conn, "INSERT INTO embedding_rows VALUES (?, 99, ?, ?)",
                (lineage.es1, lineage.cs2, lineage.cs2_chunks[0]), "FOREIGN KEY")

    def test_one_vector_per_chunk(self, lineage):  # V6
        rejects(lineage.conn, "INSERT INTO embedding_rows VALUES (?, 99, ?, ?)",
                (lineage.es1, lineage.cs1, lineage.cs1_chunks[0]), "UNIQUE")

    def test_chunk_of_a_book_not_in_its_chunk_set(self, lineage):  # V4
        rejects(lineage.conn, "INSERT INTO chunks VALUES (?, ?, 50, ?, 50, '[]', 1, 1, 't', 't', 1)",
                (new_event_id(), lineage.cs2, lineage.dv["full"]), "FOREIGN KEY")

    def test_chunk_set_cannot_use_another_books_parse(self, lineage):  # V2
        rejects(lineage.conn, "INSERT INTO chunk_set_documents VALUES (?, ?, 5, ?)",
                (lineage.cs2, lineage.dv["full"], lineage.parse["pato-1"]), "FOREIGN KEY")

    def test_one_parse_per_book_in_a_chunk_set(self, lineage):  # V2
        rejects(lineage.conn, "INSERT INTO chunk_set_documents VALUES (?, ?, 6, ?)",
                (lineage.cs2, lineage.dv["pato-1"], lineage.parse["pato-1"]), "UNIQUE")

    def test_same_content_cannot_get_a_second_id(self, lineage):
        rejects(lineage.conn,
                "INSERT INTO artifacts VALUES (?, 'chunk_set', (SELECT content_hash FROM artifacts WHERE id = ?))",
                (new_event_id(), lineage.cs1), "UNIQUE")

    def test_cannot_delete_what_is_still_used(self, lineage):
        rejects(lineage.conn, "DELETE FROM document_versions WHERE id = ?", (lineage.dv["pato-1"],), "FOREIGN KEY")

    def test_exactly_one_db_meta_row(self, lineage):
        rejects(lineage.conn, "INSERT INTO db_meta VALUES (2, 'production', ?, 'tester')", (TS,), "CHECK")
        rejects(lineage.conn, "INSERT INTO db_meta VALUES (1, 'production', ?, 'tester')", (TS,), "UNIQUE")

    def test_answerable_question_needs_a_book(self, lineage):
        rejects(lineage.conn,
                "INSERT INTO eval_questions (id, eval_set_id, qid, question, gold_pages, answerable) "
                "VALUES (?, ?, 'q9', 'q?', '[1]', 1)", (new_event_id(), lineage.ev["v1"]), "CHECK")


class TestExperimentLocks:
    def test_embedding_set_of_another_chunk_set(self, lineage):  # V7: the from-vs-recipe_from case
        rejects(lineage.conn, REVISION_SQL, (new_event_id(), lineage.exp, 2, other_lock(), lineage.cs2, lineage.es1,
                                             None, lineage.rc, TS), "FOREIGN KEY")

    def test_sparse_index_of_another_chunk_set(self, lineage):  # V7
        rejects(lineage.conn, REVISION_SQL, (new_event_id(), lineage.exp, 2, other_lock(), lineage.cs2, None,
                                             lineage.sparse[lineage.cs1], lineage.rc, TS), "FOREIGN KEY")

    def test_pipeline_that_cannot_search(self, lineage):  # V8
        rejects(lineage.conn, REVISION_SQL, (new_event_id(), lineage.exp, 2, other_lock(), lineage.cs2, None, None,
                                             lineage.rc, TS), "CHECK")

    def test_keyword_only_pipeline_is_valid_and_a_lock_is_recorded_once(self, lineage):
        params = (new_event_id(), lineage.exp, 2, other_lock(), lineage.cs2, None, lineage.sparse[lineage.cs2],
                  lineage.rc, TS)
        lineage.conn.execute(REVISION_SQL, params)
        rejects(lineage.conn, REVISION_SQL, (new_event_id(), *params[1:2], 3, *params[3:]), "UNIQUE")

    def test_stage_from_another_experiment_must_name_it(self, lineage):
        rejects(lineage.conn, "INSERT INTO experiment_stages VALUES (?, 'reranking', 'from', NULL, 'referenced')",
                (lineage.rev,), "CHECK")


class TestImmutability:  # V17
    @pytest.mark.parametrize(
        ("sql", "attribute"),
        [
            ("UPDATE chunks SET text = 'x' WHERE id = ?", "chunk"),
            ("UPDATE artifacts SET content_hash = 'x' WHERE id = ?", "cs1"),
            ("UPDATE chunk_sets SET n_chunks = 1 WHERE id = ?", "cs1"),
            ("UPDATE embedding_sets SET model = 'other' WHERE id = ?", "es1"),
            ("UPDATE experiment_revisions SET kind = 'component' WHERE id = ?", "rev"),
            ("UPDATE eval_runs SET error = 'x' WHERE id = ?", "run"),
            ("UPDATE documents SET slug = 'renamed' WHERE id = ?", "doc"),
            ("UPDATE experiments SET name = 'renamed' WHERE id = ?", "exp"),
        ],
    )
    def test_updates_rejected(self, lineage, sql, attribute):
        target = {"chunk": lineage.cs1_chunks[0], "doc": lineage.docs["pato-1"]}.get(attribute)
        target = target or getattr(lineage, attribute)
        with pytest.raises(sqlite3.IntegrityError, match="immutable|cannot change"):
            lineage.conn.execute(sql, (target,))

    def test_db_meta_role_cannot_change(self, lineage):
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            lineage.conn.execute("UPDATE db_meta SET role = 'production'")

    def test_nothing_can_be_added_to_a_finished_run(self, lineage):
        rejects(lineage.conn, "INSERT INTO eval_metrics VALUES (?, 'mrr', 0.5)", (lineage.run,), "while the evaluation")
        rejects(lineage.conn, "INSERT INTO eval_results (run_id, eval_set_id, question_id, retrieved) "
                "VALUES (?, ?, ?, '[]')", (lineage.run, lineage.ev["v1"], lineage.q1), "while the evaluation")

    def test_mutable_metadata_can_change(self, lineage):
        lineage.conn.execute("UPDATE experiments SET description = 'new', status = 'completed' WHERE id = ?",
                             (lineage.exp,))
        lineage.conn.execute("UPDATE documents SET title = 'Патологија 1' WHERE id = ?", (lineage.docs["pato-1"],))


class TestEvaluationIntegrity:
    @pytest.fixture
    def running(self, lineage):
        run = new_event_id()
        lineage.conn.execute(
            "INSERT INTO eval_runs (id, revision_id, eval_set_id, params, status, provenance, started_at, created_by) "
            "VALUES (?, ?, ?, '{}', 'running', '{}', ?, 'tester')", (run, lineage.rev, lineage.ev["v1"], TS))
        return run

    def test_result_for_a_question_of_another_eval_set(self, lineage, running):  # V16
        rejects(lineage.conn, "INSERT INTO eval_results (run_id, eval_set_id, question_id, retrieved) "
                "VALUES (?, ?, ?, '[]')", (running, lineage.ev["v2"], lineage.q_other), "FOREIGN KEY")

    def test_finished_run_needs_an_end_time(self, lineage, running):
        rejects(lineage.conn, "UPDATE eval_runs SET status = 'completed' WHERE id = ?", (running,), "CHECK")

    def test_running_run_inputs_cannot_change(self, lineage, running):
        rejects(lineage.conn, "UPDATE eval_runs SET eval_set_id = ? WHERE id = ?", (lineage.ev["v2"], running),
                "cannot change")


# --------------------------------------------------------------------------- lineage queries and keyword index


def test_ancestors_and_descendants(lineage):
    artifacts = ArtifactRepository(lineage.conn)
    ancestors = {(a.id, depth) for a, depth in artifacts.ancestors(lineage.es1)}
    assert ancestors == {
        (lineage.cs1, 1),
        (lineage.parse["pato-1"], 2), (lineage.parse["full"], 2),
        (lineage.dv["pato-1"], 3), (lineage.dv["full"], 3),
    }  # fmt: skip
    descendants = {a.id for a, _ in artifacts.descendants(lineage.dv["full"])}
    # full's PDF -> its parse -> chunk set 1 (not chunk set 2, which only has pato-1) -> its embedding set + index
    assert descendants == {lineage.parse["full"], lineage.cs1, lineage.es1, lineage.sparse[lineage.cs1]}
    assert artifacts.ancestors(lineage.dv["full"]) == []


def test_contentless_bm25_index_covers_exactly_one_chunk_set(lineage):
    """D5/D20: one FTS5 table per chunk set, rowid = chunk ordinal, no second copy of the text."""
    c, cs1 = lineage.conn, lineage.cs1
    fts = "fts_" + lineage.sparse[cs1].replace("-", "")
    c.execute(f"CREATE VIRTUAL TABLE {fts} USING fts5(text, content='', tokenize='unicode61 remove_diacritics 2')")
    c.execute(f"INSERT INTO {fts} (rowid, text) SELECT ordinal, text FROM chunks WHERE chunk_set_id = ?", (cs1,))
    hits = c.execute(
        f"SELECT ch.id FROM {fts} f JOIN chunks ch ON ch.chunk_set_id = ? AND ch.ordinal = f.rowid "
        f"WHERE {fts} MATCH '\"анемија\"' ORDER BY bm25({fts})",
        (cs1,),
    ).fetchall()
    assert {h[0] for h in hits} == {lineage.cs1_chunks[1], lineage.cs1_chunks[4]}


def test_artifact_ids_match_the_identity_rules(lineage):
    for artifact in lineage.conn.execute("SELECT id, type, content_hash FROM artifacts"):
        assert artifact["id"] == artifact_id(artifact["type"], artifact["content_hash"])

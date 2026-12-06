-- Migration 0001, SQLite-only part: immutability. Applied right after 0001_initial.sql, in the same transaction.
-- Never edit once applied (see 0001_initial.sql); changes go into a new migration.
--
-- Artifacts and everything recorded about finished work can be inserted, never updated. Only experiment
-- metadata (description, tags, status, last error), document titles and a running evaluation run can change.
-- PostgreSQL gets equivalent triggers in Phase 7.


-- Rows that are never updated -------------------------------------------------------------------------------

CREATE TRIGGER db_meta_immutable BEFORE UPDATE ON db_meta
BEGIN SELECT RAISE(ABORT, 'db_meta is immutable: a database never changes its role'); END;

CREATE TRIGGER artifacts_immutable BEFORE UPDATE ON artifacts
BEGIN SELECT RAISE(ABORT, 'artifacts are immutable: build a new artifact instead'); END;

CREATE TRIGGER artifact_builds_immutable BEFORE UPDATE ON artifact_builds
BEGIN SELECT RAISE(ABORT, 'artifact_builds are immutable'); END;

CREATE TRIGGER artifact_files_immutable BEFORE UPDATE ON artifact_files
BEGIN SELECT RAISE(ABORT, 'artifact_files are immutable'); END;

CREATE TRIGGER document_versions_immutable BEFORE UPDATE ON document_versions
BEGIN SELECT RAISE(ABORT, 'document_versions are immutable: import the new PDF as a new version'); END;

CREATE TRIGGER parses_immutable BEFORE UPDATE ON parses
BEGIN SELECT RAISE(ABORT, 'parses are immutable'); END;

CREATE TRIGGER chunk_sets_immutable BEFORE UPDATE ON chunk_sets
BEGIN SELECT RAISE(ABORT, 'chunk_sets are immutable: build a new chunk set instead'); END;

CREATE TRIGGER chunk_set_documents_immutable BEFORE UPDATE ON chunk_set_documents
BEGIN SELECT RAISE(ABORT, 'chunk_set_documents are immutable'); END;

CREATE TRIGGER chunks_immutable BEFORE UPDATE ON chunks
BEGIN SELECT RAISE(ABORT, 'chunks are immutable: build a new chunk set instead'); END;

CREATE TRIGGER embedding_sets_immutable BEFORE UPDATE ON embedding_sets
BEGIN SELECT RAISE(ABORT, 'embedding_sets are immutable'); END;

CREATE TRIGGER embedding_rows_immutable BEFORE UPDATE ON embedding_rows
BEGIN SELECT RAISE(ABORT, 'embedding_rows are immutable'); END;

CREATE TRIGGER sparse_indexes_immutable BEFORE UPDATE ON sparse_indexes
BEGIN SELECT RAISE(ABORT, 'sparse_indexes are immutable'); END;

CREATE TRIGGER dense_indexes_immutable BEFORE UPDATE ON dense_indexes
BEGIN SELECT RAISE(ABORT, 'dense_indexes are immutable'); END;

CREATE TRIGGER retrieval_configs_immutable BEFORE UPDATE ON retrieval_configs
BEGIN SELECT RAISE(ABORT, 'retrieval_configs are immutable'); END;

CREATE TRIGGER rerank_configs_immutable BEFORE UPDATE ON rerank_configs
BEGIN SELECT RAISE(ABORT, 'rerank_configs are immutable'); END;

CREATE TRIGGER eval_sets_immutable BEFORE UPDATE ON eval_sets
BEGIN SELECT RAISE(ABORT, 'eval_sets are immutable: an edited question file is a new evaluation set'); END;

CREATE TRIGGER eval_questions_immutable BEFORE UPDATE ON eval_questions
BEGIN SELECT RAISE(ABORT, 'eval_questions are immutable'); END;

CREATE TRIGGER experiment_revisions_immutable BEFORE UPDATE ON experiment_revisions
BEGIN SELECT RAISE(ABORT, 'experiment revisions are immutable: a changed spec creates a new revision'); END;

CREATE TRIGGER experiment_stages_immutable BEFORE UPDATE ON experiment_stages
BEGIN SELECT RAISE(ABORT, 'experiment_stages are immutable'); END;

CREATE TRIGGER eval_metrics_immutable BEFORE UPDATE ON eval_metrics
BEGIN SELECT RAISE(ABORT, 'eval_metrics are immutable'); END;

CREATE TRIGGER eval_results_immutable BEFORE UPDATE ON eval_results
BEGIN SELECT RAISE(ABORT, 'eval_results are immutable'); END;


-- Rows with some mutable columns ----------------------------------------------------------------------------

CREATE TRIGGER documents_identity_immutable BEFORE UPDATE OF id, slug, created_at, created_by ON documents
BEGIN SELECT RAISE(ABORT, 'a document''s id and slug cannot change'); END;

CREATE TRIGGER experiments_identity_immutable BEFORE UPDATE OF id, owner, name, created_at ON experiments
BEGIN SELECT RAISE(ABORT, 'an experiment''s id, owner and name cannot change'); END;

-- An evaluation run may change only while it is running (to record its outcome), and never its inputs.
CREATE TRIGGER eval_runs_inputs_immutable
BEFORE UPDATE OF id, revision_id, eval_set_id, params, provenance, started_at, created_by ON eval_runs
BEGIN SELECT RAISE(ABORT, 'an evaluation run''s inputs cannot change'); END;

CREATE TRIGGER eval_runs_finished_immutable BEFORE UPDATE ON eval_runs
WHEN OLD.status <> 'running'
BEGIN SELECT RAISE(ABORT, 'a finished evaluation run cannot change'); END;

-- Results and metrics can only be added to a run that is still running.
CREATE TRIGGER eval_metrics_only_while_running BEFORE INSERT ON eval_metrics
WHEN (SELECT status FROM eval_runs WHERE id = NEW.run_id) <> 'running'
BEGIN SELECT RAISE(ABORT, 'metrics can only be added while the evaluation run is running'); END;

CREATE TRIGGER eval_results_only_while_running BEFORE INSERT ON eval_results
WHEN (SELECT status FROM eval_runs WHERE id = NEW.run_id) <> 'running'
BEGIN SELECT RAISE(ABORT, 'results can only be added while the evaluation run is running'); END;

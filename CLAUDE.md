# CLAUDE.md

# Project Overview

This project is a modular, experiment-driven Retrieval-Augmented Generation (RAG) system designed for processing and retrieving information from academic PDF documents.

The system is being developed collaboratively by two developers.

The primary objectives are:

- Support multilingual academic document processing.
- Experiment with different parsing, chunking, embedding, retrieval, and reranking strategies.
- Make experiments reproducible and comparable.
- Allow compatible artifacts to be reused across experiments.
- Support collaboration through independent developer sandboxes.
- Maintain a protected authoritative production dataset.

The existing implementation must be preserved and extended rather than unnecessarily rewritten.

# 1. Existing Technology Stack

The project currently uses or explores:

- Python
- Docling for PDF parsing
- BAAI/bge-m3 for multilingual embeddings
- HybridChunker for chunking
- PostgreSQL for hosted relational storage
- SQLite for local relational storage
- sqlite-vec (current dense-vector search) and SQLite FTS5 (BM25 keyword search), fused with RRF
- FAISS for local dense-vector indexing (approved to replace sqlite-vec; not implemented yet)
- YAML for experiment configuration
- uv for dependencies (backend/pyproject.toml, backend/uv.lock), pytest and ruff

Approved architecture decisions and what each phase added are recorded in docs/implementation-log.md.
Read it before starting a phase, and update it when a phase is completed.

Always inspect the actual project dependencies and implementation before introducing alternatives.

Do not assume that every listed technology is already fully implemented.

# 2. Target Architecture

## 2.1 Remote infrastructure

There are three hosted PostgreSQL databases:

1. Authoritative production database.
2. Developer 1 sandbox.
3. Developer 2 sandbox.

All three databases should use the same logical schema.

Access rules:

- Both developers can read all three databases.
- Developer 1 can write only to Developer 1's sandbox.
- Developer 2 can write only to Developer 2's sandbox.
- Neither developer can directly modify the authoritative database through ordinary development credentials.
- Promotion into the authoritative database requires explicit approval.

Enforce permissions at the PostgreSQL level using roles and privileges, not merely application-level checks.

## 2.2 Local infrastructure

Each developer has exactly two local SQLite databases.

### production.db

A local snapshot of the authoritative PostgreSQL database.

Responsibilities:

- Hold a stable local copy of authoritative data.
- Provide a baseline for experiments.
- Be refreshed through an explicit synchronization operation.

Restrictions:

- Do not use it as an experimental workspace.
- Do not modify it through ordinary RAG operations.
- Do not automatically push changes from it to PostgreSQL.

### workspace.db

The local development and integration database.

Responsibilities:

- Store imported documents and document versions.
- Store chunk sets and chunks.
- Store embedding metadata.
- Store experiment records and dependencies.
- Store evaluation results.
- Track published artifacts.

Do not create a separate SQLite database for each experiment.

Multiple logical experiments must coexist inside workspace.db.

# 3. Experiment Architecture

Experiments must be configuration-driven and reproducible.

An experiment can reference:

- Document datasets and versions.
- Chunk sets.
- Embedding sets.
- Embedding model versions.
- FAISS indexes.
- Retrieval parameters.
- Reranking configurations.
- Evaluation datasets and results.
- Parent experiments and reused artifacts.

Use YAML configuration files.

Example:

```yaml
experiment:
  id: exp_001
  name: baseline

dataset:
  source: workspace

chunking:
  chunk_set_id: chunk_set_001

embedding:
  embedding_set_id: embedding_set_001
  model: BAAI/bge-m3

vector_store:
  type: faiss
  index_path: storage/indexes/exp_001.faiss

retrieval:
  dense: true
  sparse: true
  top_k: 10

reranking:
  enabled: false
```

This is illustrative; follow the approved implementation schema.

The RAG pipeline must be independent of individual experiments.

Switching experiments should change the selected artifacts and configuration, not require modifying the pipeline implementation.

# 4. Artifact Management

Artifacts should be independently identifiable and traceable.

Important artifact types include:

- Document versions
- Chunk sets
- Embedding sets
- FAISS indexes
- Evaluation results

Use globally unique identifiers, preferably UUIDs.

Do not rely on SQLite auto-increment IDs for artifacts that may be exchanged between developers.

Treat generated artifacts as immutable.

If an artifact needs to change, create a new version or artifact ID.

Maintain explicit dependency relationships.

Examples:

- An embedding set depends on a particular chunk set.
- A FAISS index depends on a particular embedding set.
- An evaluation depends on a particular experiment configuration and evaluation dataset.

Never silently reuse incompatible artifacts.

# 5. FAISS Storage

FAISS indexes must be stored as separate files outside SQLite.

For example:

```text
storage/
└── indexes/
    ├── exp_001.faiss
    ├── exp_002.faiss
    └── exp_003.faiss
```

Each index must have a manifest containing:

- Index ID
- Embedding set ID
- Model and model version
- Vector dimensions
- Distance metric
- Index configuration
- Vector count
- Vector-position-to-chunk-ID mapping

Never assume FAISS vector positions correspond to database IDs.

Validate index compatibility before retrieval.

Do not silently rebuild missing or stale indexes.

# 6. Experiment Composition
## Component Experiments and Experiment Composition

The experiment architecture must support independent experimentation with individual RAG components and subsequent composition of compatible components.

Distinguish between:

1. **Component experiments**: Investigate an individual component, such as parsing, chunking, embedding, dense retrieval, sparse retrieval, hybrid search, or reranking.
2. **System experiments**: Combine selected components and evaluate their behavior together as a complete RAG pipeline.

Component experiments should produce reusable, identifiable artifacts or configurations.

For example:

- An embedding experiment produces an embedding set.
- A chunking experiment produces a chunk set.
- A search experiment produces a reusable search configuration and, where applicable, sparse-index artifacts.
- A reranking experiment produces a reusable reranking configuration and model specification.

A system experiment should be able to reference artifacts and configurations produced by multiple component experiments.

Implement explicit dependency validation.

Examples:

- Embeddings must reference the exact chunk set they were generated from.
- Dense vector indexes must reference the exact embedding set they index.
- Search configurations must validate their required dense and sparse indexes.
- Query and document embeddings must be compatible.
- Evaluation results must identify the complete combination of components being tested.

Do not duplicate artifacts when they can be referenced safely.

Do not assume that the best-performing individual components will necessarily produce the best-performing combined system.

Support systematic evaluation of component combinations using consistent evaluation datasets and metrics.

The architecture should make it possible to compare combinations such as:

Embedding A1 + Dense Search
Embedding A1 + Hybrid Search
Embedding A2 + Dense Search
Embedding A2 + Hybrid Search

The experiment registry must preserve the provenance of every component used in a system experiment.
Experiments should be able to reuse compatible artifacts from other experiments.

For example:

- Experiment A produces a chunk set.
- Experiment B produces an embedding set.
- Experiment C evaluates retrieval parameters.
- Experiment D combines compatible components.

Use references to existing artifacts rather than duplicating their contents.

Validate all dependencies before running a composed experiment.

If an upstream artifact changes, dependent artifacts must be considered invalid until regenerated or explicitly validated.

Preserve parent experiment relationships and provenance.

# 7. Data Synchronization

Synchronization must be explicit.

Supported operations:

- Pull authoritative PostgreSQL data into local production.db.
- Pull published developer artifacts into local workspace.db.
- Publish selected artifacts from workspace.db to the current developer's remote sandbox.
- Promote approved artifacts into authoritative PostgreSQL.

Never publish the entire workspace database.

Publish selected, validated artifacts and their required dependencies.

Use transactions and conflict detection.

Do not automatically synchronize experimental changes.

Do not overwrite existing data without validating versions and dependencies.

# 8. Development Principles

Follow these principles throughout implementation:

1. Inspect existing code before modifying it.
2. Preserve working functionality.
3. Prefer extending existing modules over duplicating functionality.
4. Keep components modular and responsibilities clearly separated.
5. Avoid unnecessary abstractions and premature complexity.
6. Use configuration rather than hardcoded experiment parameters.
7. Keep database access behind repositories or equivalent data-access abstractions.
8. Use type hints and meaningful documentation.
9. Handle errors explicitly.
10. Never silently discard or overwrite data.
11. Write tests for new functionality.
12. Keep database migrations explicit and reversible where practical.
13. Never commit credentials or secrets.
14. Do not perform destructive operations on real databases without explicit approval.

# 9. Testing Requirements

Every new component should include appropriate tests.

Pay particular attention to:

- Database isolation.
- Artifact identity and provenance.
- Referential integrity.
- Experiment dependency validation.
- FAISS index compatibility.
- Vector-to-chunk mapping.
- Experiment composition.
- Synchronization conflicts.
- Developer access restrictions.
- Protection of authoritative production data.

Use isolated test databases and fixtures.

Never run destructive tests against real hosted databases.

# 10. Implementation Workflow

Implement the architecture incrementally.

The intended phases are:

0. Make the existing pipeline installable, runnable and tested.
1. Inspect existing project and establish architecture.
2. Design database schema and project structure.
3. Implement local SQLite infrastructure.
4. Implement experiment registry and YAML configuration.
5. Implement FAISS index management.
6. Implement experiment composition and evaluation.
7. Implement remote PostgreSQL synchronization.
8. Perform full integration audit.

Do not attempt to implement all phases simultaneously.

Before beginning a phase:

- Inspect the relevant existing code.
- Explain the proposed modifications.
- Identify dependencies and risks.

After completing a phase:

- Run relevant tests.
- Report files changed.
- Report tests executed and their results.
- Update implementation documentation.
- Identify remaining limitations.

Wait for explicit approval before proceeding to the next major phase.

# 11. Important Restrictions

- Exactly two local SQLite databases: production.db and workspace.db.
- Do not create one database per experiment.
- Do not automatically modify authoritative production data.
- Do not automatically publish experimental artifacts.
- Do not duplicate the RAG pipeline for individual experiments.
- Do not assume artifacts are compatible based solely on matching dimensions or names.
- Do not replace existing working implementations without a clear reason.
- Do not introduce unnecessary infrastructure before it is needed.
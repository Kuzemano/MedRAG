# Implementation Plan

- [x] Phase 0: Make the existing pipeline installable, runnable and tested
- [x] Phase 1: Project inspection (result: [docs/architecture.md](../architecture.md))
- [x] Phase 2: Database schema and architecture (result: [docs/data-model.md](../data-model.md), migration 0001)
- [x] Phase 3: Local SQLite infrastructure (result: `medrag db init/status/migrate`, `medrag import-pdf`; see [docs/implementation-log.md](../implementation-log.md))
- [ ] Phase 4: Experiment registry and YAML configuration (+ minimal retrieval evaluation)
- [ ] Phase 5: FAISS index management
- [ ] Phase 6: Experiment composition and evaluation
- [ ] Phase 7: Remote PostgreSQL synchronization
- [ ] Phase 8: Integration audit

What each phase actually added, and why, is recorded in [docs/implementation-log.md](../implementation-log.md).
Each phase starts only after explicit approval from the project lead.


# Plan amendments (approved 2026-12-05)

These override the phase descriptions below where they conflict. Details and reasoning: implementation log, "Decisions".

1. **Phase 0 added**: make the existing code an installable, tested package before changing the architecture.
2. **Artifact lineage is the core of the data model.** Every artifact (parsed document, chunk set, embedding set,
   index) records its parents and the settings that produced it. An experiment is a thin YAML file that
   references artifact IDs plus retrieval parameters; composition is validated referencing.
3. **Identity**: UUID per artifact, plus a settings fingerprint (parents + parameters + code version) and a content
   hash, for de-duplication and conflict detection.
4. **Provenance includes the code version** (git commit, uncommitted-changes flag), library versions and model revision.
5. **Raw Docling output is the parse artifact**; cleaning is a separate, versioned step (no re-parse to re-clean).
6. **The keyword (BM25) index is per chunk set**, so one chunk set's scores never depend on what else is loaded.
7. **FAISS replaces sqlite-vec** for dense search. The embedding set (vectors + ordered chunk IDs) is the durable
   artifact; the FAISS index is derived from it and pinned to it by its manifest. Rebuilds stay explicit.
8. **Naming**: indexes are named by their own ID, not an experiment's; experiment names are unique per developer.
9. **production.db is attached read-only** (`ATTACH ... mode=ro`) to workspace connections; references across the two
   files are validated in code.
10. **Minimal retrieval evaluation moves into Phase 4** (page-and-quote gold labels, Hit@k / Recall@k / MRR, as in
    eval/options.txt), so experiments are comparable from the start. Phase 6 extends it.
11. **The project lead is the approver** for promotion into the authoritative database.
12. **Remote PostgreSQL is deferred** (layout, schemas vs databases, remote storage for vector files): local first.
13. **Phase 1 decisions D13–D24 approved (2026-12-06)**: see docs/architecture.md §11; the detailed data model is
    docs/data-model.md. D13 refines amendment 3 (artifact IDs come from content); D14 replaces amendment 9
    (production artifacts are imported by copying rows, not attached).


# Phase 0: Make the existing pipeline installable, runnable and tested

Before changing the architecture, turn the existing code into an installable package that runs from any directory,
on machines with or without an NVIDIA GPU, and pin down its current behaviour with tests.

- Fill pyproject.toml, lock dependencies with uv; pin the libraries that change results.
- Typed environment settings in config.py (paths, device) with automatic device detection; no experiment parameters.
- Replace script-style imports and the sys.path hack with package imports.
- Tests for cleaning, chunk post-processing, storage/search behaviour, settings and importability; tests must use
  isolated temporary databases.
- Verify end to end on a real PDF that parsing output is unchanged.
- Do not change parsing, chunking, embedding or search behaviour.


# Phase 1: Inspect and understand the existing RAG project

I want to evolve this existing project into a collaborative, experiment-driven RAG development system.

**Do not modify any files yet.** First inspect the entire project structure and understand the existing implementation.

Pay particular attention to:

- PDF parsing and document processing
- Docling configuration and OCR handling
- Chunking implementation
- Embedding generation and model configuration
- Existing database code and data models
- Vector storage and retrieval
- RAG pipeline execution
- Configuration management
- Existing scripts, notebooks, and utilities

My current stack includes Python, Docling, BAAI/bge-m3 embeddings, and a HybridChunker configuration. However, inspect the actual code rather than assuming that these are the only components.

## Target architecture

I want the following architecture.

### Remote infrastructure

There will be three hosted PostgreSQL databases:

1. Authoritative production database — the canonical source of truth.
2. Developer 1 sandbox — writable only by Developer 1.
3. Developer 2 sandbox — writable only by Developer 2.

Both developers can read all three databases, but each developer can write only to their own sandbox.

All three databases should use the same logical schema.

Changes must never automatically propagate to the authoritative database. Promotion requires an explicit approval process.

### Local infrastructure

Each developer will have two local SQLite databases:

- `production.db`: a local snapshot of the authoritative PostgreSQL database. Treat it as a stable baseline and do not use it as an experimental workspace.
- `workspace.db`: the local working database. It contains imported developer contributions, experimental document/chunk data, experiment metadata, and evaluation results.

Do not create a separate SQLite database for every experiment.

Instead, maintain multiple logical experiments inside `workspace.db`.

### Experiment architecture

An experiment should be able to reference:

- A particular document dataset/version
- A particular chunk set
- An embedding model and embedding set
- A FAISS index
- Retrieval parameters
- Optional reranking configuration
- Evaluation results
- Parent experiments or reused artifacts

FAISS indexes should be stored as separate files, with metadata that reliably maps vector positions back to chunk IDs.

Experiment configurations should be YAML files.

I want to be able to switch experiments without changing the underlying RAG implementation.

I also want to be able to compose experiments by reusing compatible artifacts from multiple previous experiments.

### Synchronization

The eventual synchronization operations should be:

- Pull authoritative data into local `production.db`.
- Pull either developer's published work into local `workspace.db`.
- Publish selected work from local `workspace.db` into the current developer's remote sandbox.
- Explicitly promote approved work into the authoritative database.

Do not implement synchronization yet.

## Your tasks

1. Describe the current architecture and execution flow.
2. Identify existing components that can be reused.
3. Identify architectural gaps.
4. Propose how the target architecture maps onto the existing project.
5. Propose a revised directory structure that preserves the current project organization where practical.
6. Identify decisions that require my approval before implementation.
7. Identify potential risks, especially data duplication, conflicting IDs, stale FAISS indexes, and compatibility between artifacts.

Do not create files, install packages, change dependencies, or modify existing code.

Give me a concrete implementation plan in phases. Explain the reasoning behind important architectural decisions.








# Phase 2: Design the data architecture

Based on your inspection and the agreed target architecture, design the database schema and project structure.

Do not implement the entire system yet.

## Database design

Design a logical schema that supports:

- Documents
- Document versions
- Chunk sets
- Individual chunks
- Embedding sets
- Embedding metadata
- Experiments
- Experiment dependencies
- Evaluations
- Publications or published artifact records

Use stable globally unique identifiers, preferably UUIDs, rather than relying on independently generated SQLite auto-increment IDs. Two developers must be able to create artifacts independently without ID collisions.

Artifacts should be immutable once created. If a document is reprocessed, create a new document version or artifact version rather than silently overwriting the old one.

An experiment should reference specific artifact IDs, not just artifact names.

Define the relationships and explain which data belongs in which table.

## Important storage decisions

- Store document text, chunks, metadata, experiment records, and evaluation results in SQLite.
- Store dense vector indexes as separate FAISS files.
- Maintain a manifest for each FAISS index containing the embedding model, dimensions, index configuration, embedding set ID, and vector-to-chunk mapping.
- Do not assume that two FAISS indexes can be combined just because they have the same dimensions.
- Avoid storing duplicate copies of large artifacts unnecessarily.

## Experiment design

Design experiments so that they can reuse compatible artifacts.

For example:

- Experiment A produces a chunk set.
- Experiment B produces an embedding set using that chunk set.
- Experiment C tests different retrieval parameters.
- Experiment D combines the best compatible components from A, B, and C.

The system must validate artifact dependencies before an experiment can run.

## Project structure

Propose a directory structure that integrates with the existing project rather than replacing it unnecessarily.

The structure should separate:

- Database models and repositories
- Local database management
- Experiment configuration and registry
- Experiment composition and validation
- FAISS index management
- Evaluation
- Future remote synchronization

## Deliverables

1. Proposed schema, including primary keys and foreign keys.
2. Explanation of relationships.
3. Proposed directory structure.
4. Example YAML configuration for an experiment.
5. Example YAML configuration for a composed experiment.
6. Explanation of artifact versioning and dependency validation.
7. List of required dependencies.

Wait for my approval before implementing.




# Phase 3: Implement local SQLite infrastructure

Implement the approved local database architecture in the existing project.

I want exactly two local SQLite databases:

1. `production.db`
2. `workspace.db`

Do not create a separate SQLite database for each experiment.

## Production database

This database represents a local snapshot of the authoritative PostgreSQL database.

Requirements:

- It must be possible to initialize it.
- It must be possible to refresh it from the authoritative PostgreSQL database later.
- It should be treated as read-only during ordinary RAG experimentation.
- Experimental operations must never modify it.
- Do not assume that a PostgreSQL database can be copied directly as an SQLite file. Design a logical data transfer mechanism that handles differences between the two database engines.

## Workspace database

This is the local development and integration database.

It should contain:

- Imported documents and document versions
- Chunk sets and chunks
- Embedding metadata
- Experiment records and dependencies
- Evaluation results
- Publication metadata

It must support importing compatible artifacts from either developer's sandbox in the future.

## Implementation requirements

1. Implement the approved schema.
2. Implement database initialization.
3. Implement database connection management.
4. Implement repositories or equivalent data-access abstractions.
5. Implement schema migrations or a migration strategy.
6. Configure database paths centrally.
7. Ensure production and workspace connections cannot accidentally be confused.
8. Add basic validation and useful error handling.

Use the project's existing database technology if it already has a suitable persistence layer. Otherwise, use an appropriate Python persistence approach and explain the choice.

Do not hardcode passwords or connection strings.

Do not implement remote synchronization yet.

## Tests

Test that:

- Both databases initialize correctly.
- Their schemas are correct.
- Workspace writes do not affect production.
- Production cannot be accidentally modified through ordinary workspace operations.
- UUIDs and relationships behave correctly.
- Reinitialization does not destroy existing data.

Do not delete or overwrite existing project data.

After implementation, show me the files changed, the commands needed to initialize the databases, and the tests executed.




# Phase 4: Implement the experiment management system

Implement experiment management using the approved schema and local databases.

The goal is to make experiments configuration-driven.

## Experiment registry

Implement functionality to:

- Create an experiment.
- Retrieve an experiment.
- List experiments.
- Update mutable experiment metadata.
- Mark experiments as completed, failed, or archived.
- Record experiment creation time, owner, description, and configuration.
- Record the exact artifact versions used by an experiment.
- Record parent experiment relationships.

Do not allow existing immutable artifacts to be silently overwritten.

## YAML configuration

Create a configuration system that loads an experiment from a YAML file.

Example:

```yaml
experiment:
  id: exp_001
  name: baseline_chunking
  description: Baseline chunking configuration

dataset:
  source: workspace
  document_version_ids: []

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

evaluation:
  evaluation_set_id: null
```

Treat this as an illustrative configuration. Adapt it to the approved schema and actual project.

## Experiment execution

I want to be able to run:

```bash
python main.py --experiment exp_001
```

The application should:

1. Load the YAML configuration.
2. Resolve the experiment and its dependencies.
3. Validate that all required artifacts exist.
4. Construct the RAG pipeline using the selected artifacts and parameters.
5. Execute the pipeline.

The existing RAG implementation should remain reusable. Do not duplicate the pipeline for each experiment.

## Validation

Implement meaningful validation for:

- Missing artifacts
- Invalid configuration values
- Missing FAISS indexes
- Incorrect embedding dimensions
- Incompatible chunk and embedding sets
- Missing experiment dependencies

Provide clear error messages.

## Tests

Create tests for experiment creation, configuration loading, dependency resolution, and experiment selection.

Do not implement experiment composition or remote synchronization yet.




# Phase 5: Implement FAISS index management

Integrate FAISS into the existing embedding and retrieval pipeline.

The objective is to create independently identifiable vector indexes for different experiments without duplicating the entire database.

## Storage

Store FAISS indexes as separate files, for example:

```text
storage/
└── indexes/
    ├── exp_001.faiss
    ├── exp_002.faiss
    └── exp_003.faiss
```

Each index must have a corresponding manifest or metadata file.

## Index metadata

For every index, record:

- Index ID
- Experiment ID
- Embedding set ID
- Embedding model and version
- Vector dimension
- Distance or similarity metric
- FAISS index type and configuration
- Number of vectors
- Creation timestamp
- Mapping between FAISS vector positions and chunk IDs

The vector-to-chunk mapping is essential. Never assume that FAISS positions correspond to database IDs or that vector ordering remains unchanged.

## Functionality

Implement reusable functions to:

1. Build an index from an embedding set.
2. Save an index and its metadata.
3. Load an existing index.
4. Validate an index against its manifest and database artifacts.
5. Search the index.
6. Resolve returned vector positions to chunk IDs and then to chunk content.
7. Detect stale or incompatible indexes.

Use the embedding model and configuration selected by the experiment.

## Important constraints

- Do not mix vectors from different embedding models in the same index unless compatibility is explicitly established.
- Do not reuse an index when its underlying embedding set has changed.
- Do not silently rebuild an index when a mismatch is detected.
- Make rebuilding an explicit operation.
- Keep FAISS index files outside SQLite.
- Store only the necessary metadata and mappings in SQLite or a sidecar manifest.

Preserve the existing retrieval implementation where possible.

## Tests

Test index creation, saving, loading, searching, mapping resolution, and compatibility validation.

Include a test that verifies that a returned FAISS position resolves to the correct chunk, not merely a plausible chunk.





# Phase 6: Implement experiment composition and evaluation

Implement experiment composition and evaluation.

I want to reuse artifacts from previous experiments instead of copying entire datasets or rebuilding everything.

## Example scenario

Suppose:

- Experiment A tests different chunking strategies.
- Experiment B tests embedding models.
- Experiment C tests retrieval parameters.
- Experiment D tests reranking.

I want to create Experiment E that combines the best compatible artifacts from these experiments.

For example:

- Chunk set from A
- Embedding set from B, provided it was generated from the selected chunk set
- Retrieval configuration from C
- Reranking configuration from D

The system should reference the original artifacts rather than duplicate them.

## Composition functionality

Implement a mechanism to:

- Define parent experiments.
- Select artifacts from parent experiments.
- Create a new experiment referencing those artifacts.
- Validate compatibility before execution.
- Record the provenance of every selected artifact.

An experiment must not silently combine incompatible artifacts.

For example, if the chunk set changes, embeddings generated from the previous chunk set cannot be reused.

Similarly, a FAISS index must correspond to the exact embedding set being selected.

## Evaluation

Integrate evaluation into the experiment architecture.

An evaluation should record:

- Experiment ID
- Evaluation dataset ID
- Retrieval configuration
- Relevant metrics
- Evaluation timestamp
- Model and artifact versions

Preserve the metrics already used in the project. Allow additional metrics to be introduced without redesigning the schema.

I want to compare experiments using the same evaluation dataset and identify which components produce improvements.

## Interface

Provide a simple way to:

- List experiments.
- Inspect their configurations and dependencies.
- Compare evaluation results.
- Create a composed experiment.

A CLI is sufficient for now. Do not build a web interface.

## Tests

Test compatible composition, incompatible composition, artifact reuse, dependency tracking, and evaluation comparisons.

Make sure that composing an experiment does not modify its parent experiments or artifacts.






# Phase 7: Implement remote PostgreSQL synchronization

Now implement synchronization between the local environment and the three hosted PostgreSQL databases.

## Remote architecture

There are three independent hosted PostgreSQL databases:

1. Authoritative production database.
2. Developer 1 sandbox.
3. Developer 2 sandbox.

All three must use the same logical schema.

Both developers can read all three databases.

Developer 1 can write only to Developer 1's sandbox.

Developer 2 can write only to Developer 2's sandbox.

The authoritative database is read-only for ordinary developer workflows. Promotion requires explicit approval.

## Synchronization operations

Implement the following commands or equivalent CLI functionality:

### Pull authoritative data

```bash
python main.py db pull-production
```

This should transfer data from authoritative PostgreSQL into local `production.db`.

It must not overwrite the local database blindly. Implement appropriate version tracking and synchronization validation.

### Pull developer contributions

```bash
python main.py db pull-developer developer_1
```

This should import published artifacts from the selected developer's remote sandbox into local `workspace.db`.

Support pulling from either developer.

### Publish my work

```bash
python main.py publish exp_001
```

This should:

1. Resolve the selected experiment and its dependencies.
2. Identify the artifacts that need to be published.
3. Validate their dependencies and provenance.
4. Upload the selected artifacts to the current developer's own remote sandbox.
5. Record the publication and its version.
6. Ensure that an interrupted publication does not leave an inconsistent partial result.

Do not publish the entire local workspace database.

### Promote approved work

Design an explicit promotion workflow from a developer sandbox into the authoritative database.

This operation must require explicit approval and must never run automatically.

Do not allow a normal developer connection to bypass the approval process.

## Security

Use PostgreSQL roles and permissions to enforce access control.

Do not rely solely on Python configuration to restrict writes.

Use environment variables for connection credentials.

Do not commit credentials to the repository.

Validate the identity and destination of the publishing developer before accepting a publication.

## Data integrity

Use stable UUIDs and provenance metadata.

Detect conflicting artifact IDs and incompatible versions.

Use transactions for database writes.

Keep large FAISS index files outside PostgreSQL unless there is a compelling reason to store them there. Design a consistent way to publish and retrieve index files and their manifests.

Do not automatically synchronize local experimental changes.

## Deliverables

- Remote schema initialization or migration scripts.
- PostgreSQL role and permission setup scripts.
- Pull and publish functionality.
- Synchronization metadata.
- Conflict detection.
- Tests using isolated test databases or suitable mocks.
- Documentation explaining how to configure the three connections.

Do not execute destructive operations against any real remote database.





# Phase 8: Audit and validate the complete architecture

Perform a comprehensive review of the implemented RAG development architecture.

Do not immediately rewrite or refactor anything. First inspect the implementation and identify problems.

## Architecture to validate

The system should have:

- One authoritative hosted PostgreSQL database.
- Two developer-owned hosted PostgreSQL sandboxes.
- One local production SQLite snapshot per developer.
- One local workspace SQLite database per developer.
- Multiple logical experiments within each workspace.
- Separate FAISS index files.
- YAML experiment configurations.
- Experiment composition and dependency validation.
- Evaluation and comparison functionality.
- Explicit artifact publishing and synchronization.

## End-to-end scenarios

Verify the following workflows.

### Scenario 1: Local experiment

1. Pull authoritative data into `production.db`.
2. Import or select the relevant data in `workspace.db`.
3. Create a new experiment.
4. Generate chunks.
5. Generate embeddings.
6. Build a FAISS index.
7. Execute retrieval.
8. Evaluate the results.

### Scenario 2: Experiment composition

1. Create two experiments with different chunking strategies.
2. Compare their results.
3. Select the better chunk set.
4. Reuse compatible embedding and retrieval artifacts.
5. Create a composed experiment.
6. Verify that all dependencies are valid.

### Scenario 3: Collaboration

1. Developer 1 publishes an experiment to their sandbox.
2. Developer 2 pulls it into their local workspace.
3. Developer 2 inspects and reuses compatible artifacts.
4. Developer 2 publishes their own experiment to their own sandbox.
5. Verify that neither developer can write to the other's sandbox.

### Scenario 4: Production protection

Verify that ordinary local experiments and publishing operations cannot modify the authoritative database.

Verify that promotion is a separate, explicit, approved operation.

## Technical audit

Check for:

- Duplicate data
- Unstable identifiers
- Broken foreign keys
- Incorrect artifact dependencies
- Stale FAISS indexes
- Incorrect vector-to-chunk mappings
- Inconsistent SQLite and PostgreSQL schemas
- Unsafe synchronization behavior
- Missing transactions
- Hardcoded credentials
- Unnecessary database connections
- Unnecessary copies of large artifacts
- Broken existing RAG functionality

## Final deliverables

1. Full test results.
2. List of architectural problems found.
3. Fixes implemented.
4. Updated project directory tree.
5. Commands for initializing and operating the system.
6. Documentation for both developers.
7. A diagram showing local and remote data flows.

Do not claim a workflow works unless you have actually tested it. Clearly distinguish tested functionality from functionality that still requires real hosted PostgreSQL credentials or infrastructure.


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
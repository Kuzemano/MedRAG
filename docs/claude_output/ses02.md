Phase 2 is done: the data model is designed, and I tested it against a real SQLite database before handing it to you. This phase is design only. No existing code changed, nothing runs the new schema yet, and the 66 Phase 0 tests and lint still pass.

I took your "ok, continue with phase 2" as approval of decisions D13–D24 as I recommended them, and recorded it that way. Any of them can still change, since nothing is built on them yet.

What to review:
- backend/src/medrag/storage/migrations/0001_initial.sql: the schema, 24 tables, in SQL that both SQLite and Postgres accept.
- 0001_initial.sqlite.sql (same folder): the SQLite-only rules that make records unchangeable once written.
- docs/data-model.md: the readable reference. It covers each table, how IDs are computed, the experiment YAML format with every setting and its default, examples, and which validation rules the database enforces versus the code.

The main design choices:
- The database itself rejects bad combinations. It won't save a pipeline whose embedding set was built on a different chunk set, a vector that points to a chunk of another chunk set, or a result for a question from another question file. The code will check the same things first to give readable errors, but the database holds regardless of which code writes.
- Artifact rows hold only what follows from their content. Who built it, when, and with which library versions go in a separate builds table. If you and your teammate build the same artifact, your database rows are identical, so importing never conflicts. A second build of the same artifact simply adds a build record, which shows it is reproducible.
- Each experiment run is locked to exact artifact IDs. Editing the YAML so it resolves to different artifacts creates revision 2; revision 1 is never overwritten.
- Default settings reproduce today's pipeline. A component experiment is a few lines:
name: chunk-384
base: baseline
chunking: {build: {max_tokens: 384}}
- Each chunk set's keyword index stores no copy of the text, so it costs almost no space.

How I tested it: I loaded the schema into an in-memory SQLite database, built two books' worth of sample data with real IDs, and then tried to break every rule. All 30 checks passed. Two things were not tested:
- the SQL on a real Postgres server (that comes with Phase 7);
- importing finished evaluation runs from another database, which will need care with the "only while running" rule. That's noted for Phase 6/7.

Still open:
- The roughly 50 test questions, with PDF page numbers. Phase 4 needs them.
- Team size (D12). The schema doesn't depend on it.

Should I start Phase 3? That's the local databases:
- creating workspace.db and production.db from the migration files, with an automatic backup before every migration;
- opening production read-only, with a check that each file is the database it's expected to be;
- the ID, hashing and provenance code, plus the store for artifact files;
- the commands medrag db init, db status and import-pdf;
- tests for isolation, read-only production, unchangeable records and ID determinism.

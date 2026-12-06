Phase 0 is done: the existing pipeline now installs from a lock file, runs from any folder, picks the GPU automatically, and has tests. All 66 tests pass and the linter is clean. Its output is exactly the same as before.

How I checked nothing changed: I ran the original committed code and the new package on pato-1.pdf in the same environment.
- Parsing: the chunks, markdown and Docling JSON are byte-identical.
- Embedding: both versions wrote into separate databases; all 338 chunk rows match and every vector is bit-identical.
- Search: vector, keyword and hybrid all work, including with output redirected to a file.

What changed:
- Package and dependencies: backend/pyproject.toml is filled in and uv.lock is generated. The libraries that affect results (docling, transformers, torch and a few others) are pinned to exactly the versions you were already using. Torch comes from the CUDA build so your GPU is used. I dropped the unused chromadb and pymupdf.
- Settings: config.py now holds the data paths and the device, with automatic GPU detection. If you ask for a device that isn't there, you get an error instead of a silent switch to the CPU. Chunk size and model are left out on purpose; they become experiment settings in Phase 4.
- Fixes in the code: package imports instead of the sys.path hack, no hardcoded CUDA, and main.py no longer crashes.
- Tests: 66 tests in backend/tests/, covering cleaning, chunking, storage and search, settings, and imports. Every test uses a temporary database, never data/.
- Docs: a README with setup steps, a filled-in .env.example, Phase 0 and the decisions you approved added to Implementation-plan.md, two small fixes in CLAUDE.md, and the new log docs/implementation-log.md.

Two bugs found and fixed:
- Any output piped or written to a file crashed on Windows because of the Cyrillic text.
- If the chunk and vector counts ever differed, chunks would have been dropped silently. That now raises an error.

Things to know:
- uv isn't on your PATH. pip put it in %APPDATA%\Python\Python313\Scripts. Until you add that folder, use python -m uv ....
- Your new "From pull to run" section in docs/helper.md: I left it untouched, but steps 5–6 won't work as written. They should be cd backend, uv sync --locked, uv run medrag.
- The old repo's chunks came from a different version of the parser. 307 of the 338 pato-1 chunks differ, so the old medrag.db and full.json can't be reused as if this code made them. We'll decide how to handle them in Phase 2/3.
- New files in data/: it now holds the parsed pato-1 files and a medrag.db. Both are ignored by git.
- Nothing is committed yet.
- Still open: how big is the team? start.md says 3 people, CLAUDE.md says 2.

The log has full details for each file and four more findings for later phases, such as во missing from the stopword list.

Should I go ahead with Phase 1? Most of the inspection is already done from our earlier discussion. What's left is the proposed directory structure and a detailed plan for each phase, so it will be short.
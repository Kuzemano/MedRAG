# MedRAG — Restructuring plan and Git workflow

> Draft, 2026-12-02. For a team of 3. Companion to `PRD.md`.

---

## 1. Where the repo is now

| Problem | Where | Why it matters |
|---|---|---|
| Scripts, not a package | `from cleaning import ...` in `pdf_parser.py`; `sys.path.insert` in `embed.py` | Code only works when run from one specific folder; you can't import one part from another cleanly, and tests can't import it either |
| Code, data and notes are mixed together | `parsing/book_pymupdf.md` (2,900 lines of output), `database/medrag.db` next to `db.py`, `.txt` notes next to code | Noisy diffs and merge conflicts, and the repo grows |
| Experiments are committed | `embedding/idk.py`, `parsing/small_parser.py` | Nobody knows what is real code |
| `__pycache__/*.pyc` is tracked | `parsing/__pycache__/` | Conflicts on every merge (it was committed before `.gitignore` excluded it) |
| Postgres leftovers next to SQLite | `database/docker-compose.yml`, `database/init/` | Two "truths" about the database |
| GPU is hardcoded | `AcceleratorDevice.CUDA` in `pdf_parser.py` | Breaks on a teammate's laptop without an NVIDIA GPU |
| Dependencies | `requerments.txt` (typo); unused `chromadb`; `pymupdf*` only used by an experiment; no Python version pinned | Each person's setup ends up different |
| No tests, no CI | — | Nothing catches a broken parser before it's merged |
| Changelog by hand | `parsing/docs.md` "documentation after every commit" | Duplicates git history and goes stale; it belongs in PR descriptions |
| Empty folder | `search/` | Search actually lives in `database/db.py` |

---

## 2. General restructuring principles

1. **One installable Python package, `medrag`.** It goes under `backend/src/medrag/` with a `pyproject.toml`. Imports become `from medrag.ingestion.cleaning import clean_document` everywhere, and the `sys.path` hacks disappear.
2. **Organise by pipeline stage, with dependencies pointing one way.**
   `ingestion → embedding → storage → retrieval → generation → api/cli`
   A stage may import from the stages to its left, never from the right. Then each person can own one stage without stepping on the others.
3. **Put storage behind an interface.** All SQL lives in `storage/`. Retrieval calls `store.vector_search(...)` and never touches SQL directly. Migrating to Postgres then means writing `storage/postgres.py`, not editing the whole codebase.
4. **One config module.** Paths, model names, the device (`auto` → cuda/mps/cpu), the DB URL and the LLM key are read from environment variables or `.env`. Nothing is hardcoded.
5. **Keep data out of git.** Put `data/` (PDFs, parsed output, `.db`) in `.gitignore`. Only small test fixtures get committed. The textbooks are copyrighted, so they must never end up in the repo.
6. **One CLI instead of running files directly.** `medrag ingest book.pdf`, `medrag search "..."`, `medrag ask "..." --format short`, `medrag batch questions.txt`. The FastAPI app calls the same functions.
7. **Evaluation as its own folder.** The QA dataset plus an `eval` script that runs on every major change (PRD §11).
8. **Experiments in `scripts/` or `notebooks/`**, clearly labelled and allowed to be messy, never imported by the package.
9. **Docs in one place.** `docs/` holds the PRD, architecture notes and short **decision records** (e.g. "why SQLite instead of Postgres"). Rough ideas go in `docs/notes/`.
10. **A monorepo for now.** Backend, frontend, eval and deploy live in one repo, which is easiest for 3 people. If the .NET/Spring Boot auth app arrives, it can be a separate repo that calls this service.

---

## 3. Target folder structure

```
medrag/
├── README.md                     # what it is, setup in 5 commands, how to run
├── .gitignore
├── .env.example                  # every config key with a dummy value (never the real .env)
├── .pre-commit-config.yaml       # ruff format + lint before each commit
├── .github/
│   ├── workflows/
│   │   ├── backend-ci.yml        # lint + tests on every PR
│   │   └── frontend-ci.yml       # (later) build + lint
│   ├── pull_request_template.md  # what / why / how tested / screenshots
│   └── CODEOWNERS                # who reviews which folder
│
├── backend/
│   ├── pyproject.toml            # deps, Python version, `medrag` CLI entry point
│   ├── uv.lock                   # locked dependency versions (same setup on all 3 machines)
│   ├── src/medrag/
│   │   ├── __init__.py
│   │   ├── config.py             # settings from env: paths, models, device, DB URL, LLM key
│   │   ├── devices.py            # auto-select cuda → mps → cpu (later: ONNX/DirectML)
│   │   ├── models.py             # shared dataclasses: Chunk, Document, Hit, Answer, Citation
│   │   │
│   │   ├── ingestion/
│   │   │   ├── parser.py         # ← parsing/pdf_parser.py (Docling conversion only)
│   │   │   ├── cleaning.py       # ← parsing/cleaning.py
│   │   │   ├── chunking.py       # ← HybridChunker + attach_lead_ins (split out of pdf_parser.py)
│   │   │   └── pipeline.py       # parse → clean → chunk → embed → store, with progress callbacks
│   │   │
│   │   ├── embedding/
│   │   │   └── encoder.py        # ← load_model / embed from embedding/embed.py
│   │   │
│   │   ├── storage/
│   │   │   ├── base.py           # Store interface: add_document, vector_search, keyword_search, ...
│   │   │   ├── sqlite.py         # ← database/db.py
│   │   │   ├── schema_sqlite.sql # ← database/schema.sql
│   │   │   └── postgres.py       # (later)
│   │   │
│   │   ├── retrieval/
│   │   │   ├── query_rewrite.py  # original + 3 generated searches (PRD §6.2.1)
│   │   │   ├── hybrid.py         # vector + keyword + RRF (← hybrid_search)
│   │   │   ├── rerank.py         # BGE reranker v2 m3
│   │   │   └── expand.py         # neighbours / parents (← expand_hits)
│   │   │
│   │   ├── generation/
│   │   │   ├── llm.py            # LLM client (provider TBD)
│   │   │   ├── prompts.py        # grounded-answer prompts, Macedonian
│   │   │   └── answer.py         # short / long / both formats, citations, insufficient evidence
│   │   │
│   │   ├── batch/
│   │   │   ├── questions.py      # split .txt / .pdf into questions
│   │   │   └── export.py         # md / pdf / docx / csv, short / long / both
│   │   │
│   │   ├── api/                  # FastAPI
│   │   │   ├── main.py           # app + lifespan (load models once)
│   │   │   ├── schemas.py        # request/response models
│   │   │   └── routes/           # documents.py, ask.py, search.py, batches.py, jobs.py
│   │   │
│   │   └── cli.py                # `medrag ingest | search | ask | batch | eval`
│   │
│   ├── tests/
│   │   ├── fixtures/             # 2–3 page sample PDF (copyright-free), small chunks.jsonl
│   │   ├── test_cleaning.py
│   │   ├── test_chunking.py      # e.g. attach_lead_ins edge cases from ideas.txt
│   │   ├── test_storage.py
│   │   └── test_retrieval.py
│   └── scripts/                  # one-off experiments (← small_parser.py etc.), not imported
│
├── frontend/                     # (M5) React + Vite + TypeScript
│   ├── package.json
│   └── src/
│
├── eval/
│   ├── datasets/qa_v1.jsonl      # question, expected answer, book, pages
│   ├── run_eval.py               # recall@k, MRR, faithfulness, citation accuracy
│   └── results/                  # gitignored, or only summary tables committed
│
├── deploy/
│   ├── Dockerfile.backend
│   ├── Dockerfile.frontend
│   ├── docker-compose.yml        # backend + frontend (+ postgres profile later)
│   └── postgres/init/            # ← database/init (kept for the migration)
│
├── docs/
│   ├── PRD.md                    # ← ideas/PRD.md
│   ├── architecture.md
│   ├── decisions/                # short decision records
│   │   ├── 0001-docling-for-parsing.md
│   │   ├── 0002-bge-m3-embeddings.md
│   │   └── 0003-sqlite-first-postgres-later.md
│   └── notes/                    # ← ideas/ideas.txt, ideas/start.md, parsing.txt, embedding.txt
│
└── data/                         # GITIGNORED — local only
    ├── pdfs/                     # ← example_pdfs/
    ├── parsed/
    └── medrag.db
```

### What moves where

| Now | Goes to |
|---|---|
| `parsing/pdf_parser.py` | `backend/src/medrag/ingestion/parser.py` + `chunking.py` |
| `parsing/cleaning.py` | `backend/src/medrag/ingestion/cleaning.py` |
| `embedding/embed.py` | `embedding/encoder.py` (model), `ingestion/pipeline.py` (store), `cli.py` (argparse) |
| `database/db.py`, `schema.sql` | `storage/sqlite.py`, `storage/schema_sqlite.sql`; search functions → `retrieval/` |
| `database/docker-compose.yml`, `init/` | `deploy/` |
| `ideas/*`, `parsing/*.txt`, `embedding/*.txt` | `docs/`, `docs/notes/` |
| `parsing/docs.md` | Its history is already in git; useful parts go into `README.md` / `docs/architecture.md` |
| `parsing/small_parser.py` | `backend/scripts/` (or delete) |
| `embedding/idk.py`, `parsing/book_pymupdf.md`, `parsing/__pycache__/`, `search/` | **delete** |
| `example_pdfs/`, `database/medrag.db` | `data/` (gitignored) |
| `requerments.txt` | `backend/pyproject.toml` + `uv.lock`; drop `chromadb` and `pymupdf*` unless still needed |

### How to do the move (one PR, without losing history)
1. Merge or finish `feature_parsing` first, so nobody has open work on the old paths.
2. In one PR, **only move files** with `git mv` and fix the imports, so that history follows each file (`git log --follow`). Make no behaviour changes in that PR.
3. Then run `git rm -r --cached parsing/__pycache__`, update `.gitignore`, and delete the dead files.
4. Then add `pyproject.toml`, the config module and device auto-detection, the CLI, and a first test, as separate small PRs.
5. All three of you rebase or merge onto the new structure the same day.

---

## 4. Git workflow for 3 people

### Recommendation: **GitHub Flow** (short-lived feature branches off `main` + pull requests)

The repo currently has `main`, `develop`, `releases` and feature branches. That is **Git Flow**, which is built for products that ship versioned releases while supporting older ones. For 3 people and one deployed service, it mostly adds merge overhead: work drifts between `develop` and `main`, and the extra merges create conflicts. GitHub Flow is simpler and enough:

```
main ──●────────●──────────●────────●──▶   (always works; deploys come from here)
        \      /  \        /  \      /
         feat/reranker   fix/lead-in   feat/fastapi-ask
         (1–3 days)       (hours)        (1–3 days)
```

**Rules**
1. **`main` is protected:** no direct pushes, merges only via pull request, CI has to pass, and **1 approval** from one of the other two people.
2. **One branch per task, short-lived** (ideally under 3 days). Start from an up-to-date `main`. If something is big, split it or hide it behind a flag; don't keep a branch open for weeks.
3. **Branch names:** `feat/reranker`, `fix/lead-in-empty-headings`, `docs/prd-graphrag`, `refactor/package-layout`, `exp/qwen3-embedding` (experiments that may never merge).
4. **Commit messages** follow Conventional Commits: `feat(retrieval): add bge reranker`, `fix(chunking): ...`, `docs: ...`. This makes it easy to see what each commit does and to generate a changelog later.
5. **Squash-merge** PRs, so `main` gets one clean commit per feature. Delete the branch after merging.
6. **Keep branches current:** `git pull --rebase origin main` (or merge `main` into the branch) at least daily while a branch is open.
7. **Releases are tags, not branches:** `v0.1.0` when the pilot is deployed, with GitHub Releases for notes. The `develop` and `releases` branches can be deleted once their work is in `main`.
8. **PR template:** *What / Why / How tested / Screenshots (UI) / Does the DB schema or embedding model change? (does everything need re-indexing?)*
9. **CODEOWNERS**, so the right person reviews automatically. For example, person A owns `ingestion/` and `storage/`, person B owns `retrieval/`, `generation/` and `eval/`, and person C owns `api/` and `frontend/`. These are reviewers, not exclusive owners; anyone can change anything.
10. **CI on every PR:** `ruff` (lint + format) and `pytest` on small fixtures, all on CPU so it runs on GitHub's free runners. Never download big models in CI; mock them or use a tiny model.

### What not to put in git
- PDFs, `.db` files, parsed outputs, model weights: put them in `data/` and gitignore it. To share a processed book among the 3 of you, use a shared drive or storage bucket, or simply re-run `medrag ingest`.
- `.env` with API keys: only `.env.example` is committed.
- Notebooks with large outputs: clear the outputs before committing, or use `nbstripout`.

### Daily routine
```bash
git switch main && git pull
git switch -c feat/my-task
# ... work, commit small and often ...
git fetch origin && git rebase origin/main     # stay current
git push -u origin feat/my-task                 # open PR, ask for review
# after approval → squash-merge on GitHub → delete branch
```

---

## 5. Task management

### Recommendation: **GitHub Projects** (with GitHub Issues)
The code, pull requests and reviews are already on GitHub, so tasks should live there too:
- Free, and nothing new to sign up for or pay.
- Issues link to code: writing `Closes #12` in a PR description moves the card to **Done** when the PR merges.
- PRD milestones (M1–M9) become **GitHub Milestones**, each showing its progress.
- One board for the 3 of you, with a kanban view and a table/roadmap view.

**Setup**
1. Create a Project (Board view) with columns **Backlog → Todo → In progress → In review → Done**.
2. Create Milestones `M1 Better chunks`, `M2 Answering`, ... from PRD §13.
3. Labels by area: `ingestion`, `retrieval`, `generation`, `api`, `frontend`, `eval`, `infra`, `docs`. Labels by type: `bug`, `feature`, `research`.
4. Issues use the requirement IDs from the PRD in the title, e.g. `RET-10: multi-query rewriting`, `ING-8: store bounding boxes`.
5. One issue = one branch = one PR: `feat/ret-10-query-rewrite` → PR with `Closes #23`.
6. A 15-minute weekly sync: everyone moves their cards and picks what's next from **Todo**.

**Alternatives**
| Tool | When to choose it |
|---|---|
| **Linear** | If you want a faster, nicer interface with sprints ("cycles"). Has a free tier and good GitHub integration (check current limits) |
| **Notion** | If you also want a shared wiki and notes; weaker link to code |
| **Trello** | The simplest kanban; no link to code |
| **Jira** | Overkill for 3 people |

Medical Book RAG v1
My recommended starting point
Document ingestion
- Parser: Docling
- OCR fallback: OCR-capable document processing
- Preserve page numbers, headings, tables, and figures

Chunking
- Structure-aware chunking
- Parent-child hierarchy
- Child: 350–500 tokens
- Parent: 1,500–2,500 tokens
- Overlap: 50–80 tokens

Embeddings
- Primary: BGE-M3
- Benchmark: multilingual-e5-large
- Store original text separately from embedding text

Retrieval
- Dense vector search
- BM25
- Reciprocal Rank Fusion
- Book-level metadata filtering
- 30–40 initial candidates per retriever

Post-retrieval
- BGE Reranker v2 M3
- Top 5–8 child chunks
- Parent expansion
- Deduplication
- Context ordering

Generation
- Grounded LLM
- Claim-level citations
- PDF page references
- Explicit insufficient-evidence response
- Educational-use and medical safety boundaries

Infrastructure
- Python
- PostgreSQL
- pgvector
- PostgreSQL full-text search
- Docker Compose
- Background ingestion workers

Evaluation
- RAGAS
- RAGChecker
- Custom medical textbook QA dataset
- Citation verification



I've read through the repo and the docs. Here's my honest take.

Verdict

The structure you're aiming for (in docs/RESTRUCTURE.md) is good. It fits a RAG app, it can grow, and it works for 3 people. What's actually in the repo right now isn't there yet: the last commit moved files into new folders, but the code still works like loose scripts. You're about 30% through your own plan.

What's good

- Pipeline-stage layout (ingestion → embedding → storage → retrieval → generation → api). This is the right way to split a RAG system, and it gives each of the three of you a clear area to own.
- Data is out of git. data/ is gitignored, and that matters with a 300 MB copyrighted textbook sitting in it. deploy/.env isn't tracked either.
- "SQLite first, Postgres later" with a storage interface is the right call at this stage.
- The docs (PRD, kanban, restructure plan) are unusually good for a student or early project. Honestly, the planning is ahead of the code.

What's wrong right now

1. It isn't a package yet. There's no pyproject.toml and no __init__.py anywhere. pdf_parser.py still does from cleaning import clean_document (line 25), and embed.py still uses the sys.path.insert hack. Things only run as scripts from the repo root. Tests can't import this code, and a FastAPI app couldn't either.
2. Duplicate files. parsing/pdf_parser.py and ideas/ideas.txt are still tracked alongside their new copies. Someone will edit the wrong one.
3. Two databases. The code is SQLite (storage/schema.sql), but deploy/ has a Postgres/pgvector compose file with its own 91-line schema that has already drifted from the SQLite one. There's also 01-init.sql and 01_schema.sql, which both start with 01, and one is a single line. Your own plan lists this as a problem, and it's still there.
4. The GPU is still hardcoded (AcceleratorDevice.CUDA, pdf_parser.py:84). It will crash for any teammate without an NVIDIA card.
5. Unused dependencies, nothing locked: chromadb and the three pymupdf* packages are still in requirements.txt. No Python version is pinned, so three machines will end up with three different environments.
6. Lots of empty folders (api/routes, retrieval, generation, batch, tests/fixtures). Empty folders look organised but give no structure. Search actually lives in storage/db.py.
7. Junk in backend/scripts/: idk.py and a 2,900-line generated book_pymupdf.md.

Is it scalable?

The design is. The code isn't yet, and that's normal at this stage. The one real scaling risk is that search logic (hybrid_search, expand_hits, RRF) sits inside storage/db.py mixed in with raw SQL. If retrieval code keeps calling SQLite directly, moving to Postgres later means rewriting everything. Put the interface (storage/base.py) in place before retrieval/ and api/ start depending on it. SQLite itself is fine up to the pilot.

Is it good for 3 people?

Not yet, but this has less to do with folders than with process:
- All 7 commits come from one author. The team workflow hasn't actually been tried yet.
- You still have main, develop, releases, list and feature_parsing branches. That's Git Flow, which your own doc says to drop. Pick GitHub Flow and delete the rest.
- There's no CI, no tests, no README with setup steps, and no .env.example. A teammate who clones the repo today can't get it running without asking you.
- Commit messages like "allin one" won't work once three people are reading the history.

Do these in order

1. Delete the duplicates (parsing/, ideas/, idk.py, book_pymupdf.md) and remove chromadb/pymupdf if you don't need them.
2. Add pyproject.toml and __init__.py files, and switch to medrag.* imports. Remove the sys.path hack.
3. Add config.py with automatic device detection, which fixes the CUDA crash.
4. Add a README, a .env.example, and a locked dependency file (uv). Then have a teammate clone the repo and get it running from the README alone. That's the real test.
5. Add one pytest test (cleaning is the easiest place to start) and a GitHub Actions workflow running ruff and pytest. Protect main.
6. Mark the Postgres files in deploy/ as "future" or move them aside until you actually migrate.

Steps 1–4 are about half a day of work and fix most of what's wrong. I can do steps 1–3 as a single move-only PR if you'd like.











You don't need a CS degree's worth of this. There's a fairly small set of concepts, and you can learn them in a sensible order. Here they are, each tied to your repo, with where to learn it.

First, the two things you asked about

pyproject.toml is your project's ID card. TOML is just a config file format, like JSON but easier to read. This one file tells Python and its tools:
- what the project is called and which Python version it needs
- which libraries it depends on (this replaces requirements.txt)
- what command-line commands it provides (e.g. medrag ingest)
- settings for tools like ruff and pytest

Once it exists, pip install -e . (or uv sync) installs your own code as a package. Then from medrag.storage.db import connect works from any folder, which is why you can delete the sys.path.insert hack.

__init__.py marks a folder as a Python package. With medrag/storage/__init__.py in place, Python treats medrag.storage as something you can import. It's usually empty. Modern Python can sometimes work without it, but add it anyway because tools behave more predictably.

You learn both by doing them, not by reading about them. Set them up in this repo and they'll make sense within an hour.

What to learn, in order

Level 1: Python project mechanics (this week)

Concept: Modules, packages, imports, src/ layout
Why you need it: Your import errors and sys.path hacks
Learn it from: Real Python: "Python Modules and
  Packages", then "Absolute vs Relative Imports"
────────────────────────────────────────
Concept: pyproject.toml and packaging
Why you need it: Installing your code, managing
  dependencies
Learn it from: packaging.python.org → "Packaging Python
  Projects" tutorial
────────────────────────────────────────
Concept: Virtual environments and lock files
Why you need it: All 3 of you get identical setups
Learn it from: uv docs (docs.astral.sh/uv), "Working on
  projects" section. Use uv: it handles venvs,
  dependencies and lock files in one tool
────────────────────────────────────────
Concept: Linting and formatting (ruff)
Why you need it: No arguments about style, fewer bugs
Learn it from: docs.astral.sh/ruff, about 20 minutes
────────────────────────────────────────
Concept: Testing with pytest
Why you need it: Knowing a change didn't break the
  parser
Learn it from: pytest docs "Get Started", then Brian
  Okken's Python Testing with pytest (book)

The best single resource for this level: Claudio Jolowicz's Hypermodern Python (the blog series is free, and there's a book version). It walks through setting up a real Python project from zero, which is exactly what you're doing.

Level 2: Code architecture (next 2–3 weeks)

┌───────────────────────────┬─────────────────────────┐
│          Concept          │      In your repo       │
├───────────────────────────┼─────────────────────────┤
│ Separation of concerns    │ Your pipeline stages.   │
│ and layering              │ Dependencies point only │
│                           │  one way                │
├───────────────────────────┼─────────────────────────┤
│                           │ The storage/base.py     │
│ Repository pattern /      │ idea, which makes the   │
│ interfaces                │ SQLite → Postgres       │
│                           │ switch cheap            │
├───────────────────────────┼─────────────────────────┤
│ Dependency injection      │ Passing the DB          │
│ (passing things in rather │ connection or model     │
│  than hardcoding them)    │ into functions instead  │
│                           │ of creating them inside │
├───────────────────────────┼─────────────────────────┤
│ Configuration from the    │ config.py, .env, no     │
│ environment               │ hardcoded CUDA          │
├───────────────────────────┼─────────────────────────┤
│ Type hints and            │ Shared Chunk, Hit and   │
│ dataclasses/Pydantic      │ Answer types between    │
│                           │ teammates               │
└───────────────────────────┴─────────────────────────┘

Learn it from: Architecture Patterns with Python (Percival & Gregory), which is free online at cosmicpython.com. It's the most useful book for you specifically. Chapters 1–2 (domain model and repository pattern) are exactly your storage interface problem. Also read The Twelve-Factor App (12factor.net), which takes about 30 minutes. It explains config, environments and deployment principles, so you'll know why .env exists.

Level 3: Team workflow (start in parallel with Level 1)

Concept: Git beyond add/commit/push: branching, rebase,
  merge conflicts
Learn it from: Pro Git, free at git-scm.com/book,
  chapters 2–3. Practice at learngitbranching.js.org
────────────────────────────────────────
Concept: GitHub Flow and pull requests
Learn it from: docs.github.com → "GitHub flow" (one
  page)
────────────────────────────────────────
Concept: Code review
Learn it from: Google's Engineering Practices guide
  (google.github.io/eng-practices). It's short and shows
  you how to review teammates' PRs well
────────────────────────────────────────
Concept: Conventional Commits
Learn it from: conventionalcommits.org, one page
────────────────────────────────────────
Concept: CI with GitHub Actions
Learn it from: docs.github.com → "Building and testing
  Python"
────────────────────────────────────────
Concept: Decision records (ADRs)
Learn it from: Search "Michael Nygard ADR", a one-page
  format

Level 4: Orchestration and deployment (when you reach M4–M7)

┌────────────────────────┬────────────────────────────┐
│        Concept         │       Learn it from        │
├────────────────────────┼────────────────────────────┤
│ Docker and Docker      │ Docker's official "Get     │
│ Compose                │ started" guide             │
├────────────────────────┼────────────────────────────┤
│ FastAPI (with a        │ The FastAPI docs tutorial, │
│ background job queue   │  which is one of the best  │
│ for ingestion)         │ docs anywhere              │
├────────────────────────┼────────────────────────────┤
│ Logging and basic      │ Real Python: "Logging in   │
│ monitoring             │ Python"                    │
└────────────────────────┴────────────────────────────┘


Background: general dev skills

MIT's "The Missing Semester" (missing.csail.mit.edu) covers the shell, git, debugging and tooling. It fills the gaps that courses skip.

How to actually learn it

Don't read everything first. Learn one concept, then apply it to MedRAG that same day:
1. Read the packaging tutorial → add pyproject.toml and __init__.py → fix the imports.
2. Read the uv docs → switch to uv and commit uv.lock.
3. Read the pytest intro → write one test for cleaning.py.
4. Read the GitHub Actions page → have CI run that test.
5. Read Cosmic Python chapter 2 → write storage/base.py.

At each step you can ask me to explain what a file does or why it's there, and you end up with a properly set up repo and the understanding to lead it.

One thing about being the lead: you don't need to be the best coder of the three. Your job is to make the repo easy to work in: a README anyone can follow, CI that catches mistakes, and clear ownership of each part. That's what Levels 1 and 3 give you, so start with those.

I can also turn this into a checklist page you can track progress on and share with your teammates.


























Short answers first

- Yes, use kanban, but keep it light. It suits a 3-person team building something exploratory. Scrum (sprints, story points, retros) is too much overhead for you. Kanban plus a 20-minute weekly sync is enough.
- Don't keep the board in docs/KANBAN.md. A markdown board goes stale because nobody updates a file. Use GitHub Projects: cards are GitHub Issues, and they move to Done automatically when a PR closes them.
- A new repo is a reasonable choice. There are only 7 commits from one person, so you lose little history. Just don't copy data/, .env or the junk files into it.

Branches: keep it simple

main  ← the only long-lived branch. Always works. Protected.
 ├── feat/fastapi-ask      (1–3 days, then PR → squash-merge → delete)
 ├── fix/cuda-hardcoded
 └── docs/readme-setup
- No develop and no releases branch. Mark releases with tags (v0.1.0).
- Branch names: feat/, fix/, refactor/, docs/, exp/ (for experiments that may never merge).
- Include the issue number: feat/12-reranker. In the PR description, write Closes #12 and the card moves itself to Done.

Branch protection on main (Settings → Branches → add rule):
- Require a pull request with 1 approval
- Require CI to pass
- Block force pushes
- Allow squash merge only, and delete branches automatically after merge

The repo template

Start with only what's real. Add folders when code goes into them, not before (you saw the empty-folder problem last time).

medrag/
├── README.md                  # what it is + setup in ≤5 commands + how to run
├── .gitignore                 # data/, .env, __pycache__/, .venv/, *.db
├── .env.example               # every config key with fake values
├── .pre-commit-config.yaml    # ruff runs before every commit
├── .github/
│   ├── workflows/ci.yml       # ruff + pytest on every PR
│   ├── pull_request_template.md
│   ├── ISSUE_TEMPLATE/
│   │   ├── feature.md
│   │   ├── bug.md
│   │   └── research.md        # "try X, report findings" (you'll have many of these)
│   └── CODEOWNERS
├── backend/
│   ├── pyproject.toml
│   ├── uv.lock
│   ├── src/medrag/
│   │   ├── __init__.py
│   │   ├── config.py
│   │   ├── ingestion/   (__init__, parser, cleaning, chunking)
│   │   ├── embedding/   (__init__, encoder)
│   │   └── storage/     (__init__, base, sqlite, schema.sql)
│   └── tests/
│       ├── fixtures/          # tiny copyright-free PDF
│       └── test_cleaning.py
├── eval/                      # once a QA dataset exists
├── docs/
│   ├── PRD.md
│   ├── decisions/             # ADRs: 0001-sqlite-first.md, ...
│   └── notes/
└── data/                      # gitignored
Add retrieval/, generation/, api/, frontend/ and deploy/ in the PR that puts real code in them.

PR template (.github/pull_request_template.md):
## What
## Why
Closes #
## How I tested it
## Checklist
- [ ] Changes the DB schema or embedding model (everything must be re-indexed)
- [ ] Adds a dependency (uv.lock updated)

CODEOWNERS, so reviewers get requested automatically:
/backend/src/medrag/ingestion/   @you
/backend/src/medrag/retrieval/   @teammate2
/backend/src/medrag/api/         @teammate3

The kanban board (GitHub Projects)

Columns: Backlog → Ready → In progress → In review → Done

┌───────────────────────────┬─────────────────────────┐
│           Rule            │           Why           │
├───────────────────────────┼─────────────────────────┤
│ Every card is an Issue,   │ The board updates       │
│ and every PR closes one   │ itself                  │
├───────────────────────────┼─────────────────────────┤
│ WIP limit: at most 2      │ Stops half-finished     │
│ cards In progress per     │ work from piling up.    │
│ person                    │ This is the most        │
│                           │ important rule          │
├───────────────────────────┼─────────────────────────┤
│ A card in Ready fits in   │                         │
│ ≤3 days and has a clear   │ Vague cards stall       │
│ "done when…"              │                         │
├───────────────────────────┼─────────────────────────┤
│ Milestones = your PRD     │ Shows progress toward   │
│ milestones (M1, M2, … M7) │ each goal               │
├───────────────────────────┼─────────────────────────┤
│ Labels: area (ingestion,  │                         │
│ retrieval, api, frontend, │ Lets you filter by      │
│  eval, infra) + type      │ person or type of work  │
│ (feature, bug, research)  │                         │
├───────────────────────────┼─────────────────────────┤
│ Use the Board view for    │                         │
│ daily work, the Table     │ Built into Projects     │
│ view for planning         │                         │
└───────────────────────────┴─────────────────────────┘

Weekly sync (20 min):
1. Walk the board from right to left: what's done, what's in review, what's blocked.
2. Clear the review queue first. Finishing work matters more than starting new work.
3. Pull the next cards from Backlog into Ready.

As lead, your main job on the board is keeping Ready stocked with clear, small cards so nobody sits idle or works on something vague.

Setup order for the new repo

1. Create the repo on GitHub with a README and a Python .gitignore. Add data/ and .env to it.
2. Add the template files (pyproject, CI, PR/issue templates, CODEOWNERS, pre-commit).
3. Turn on branch protection.
4. Create the Project board, labels and milestones. Turn your KANBAN.md cards into Issues.
5. Move the code over in one PR, already as a proper package with fixed imports, no duplicates and auto device detection.
6. Each teammate clones it and follows the README. If anyone gets stuck, fix the README.
7. Archive the old repo.

I can generate the whole template locally (pyproject, CI workflow, templates, pre-commit, README skeleton, and the migrated code as a package) so all you do is push it. I can also write a script that creates the labels, milestones and issues from KANBAN.md using the gh CLI.






rag_project/
│
├── config/
│   ├── settings.py
│   └── database.py
│
├── database/
│   ├── models/
│   ├── repositories/
│   ├── synchronization/
│   │   ├── pull.py
│   │   ├── publish.py
│   │   └── validate.py
│   └── migrations/
│
├── storage/
│   ├── production/
│   │   └── production.db
│   │
│   ├── workspace/
│   │   └── workspace.db
│   │
│   └── indexes/
│       ├── exp_001.faiss
│       └── exp_004.faiss
│
├── experiments/
│   ├── configurations/
│   │   ├── baseline.yaml
│   │   ├── exp_001.yaml
│   │   └── exp_004.yaml
│   │
│   ├── registry.py
│   ├── composer.py
│   ├── evaluator.py
│   └── publisher.py
│
├── parsing/
├── embedding/
├── retrieval/
├── generation/
│
└── main.py


8. One more feature I'd strongly recommend: experiment comparison
Once you have this architecture, you can create an experiment comparison module.

Imagine running:
python main.py compare exp_001 exp_002 exp_004


And getting:
Metric	EXP 001	EXP 002	EXP 004
Recall@5	0.72	0.76	0.84
Recall@10	0.81	0.86	0.91
MRR	0.68	0.73	0.82
Retrieval latency	35 ms	42 ms	68 ms



Phase	What to implement
1	SQLite schemas and SQLAlchemy repositories
2	Production snapshot and workspace initialization
3	Experiment registry and YAML configurations
4	Experiment-specific chunk sets
5	Easy experiment switching
6	FAISS index management
7	Experiment composition and dependency validation
8	Evaluation and comparison
9	Remote PostgreSQL publishing and importing
# MedRAG — Product Requirements Document

> **Status:** rough draft v0.1 (2026-12-02). Anything marked **TBD** is still undecided or needs measuring.

---

## 1. Summary

MedRAG lets medical students ask questions about their own textbooks (mostly Macedonian and in Cyrillic) and get answers based only on those books. Every answer shows **exactly where in the book** its information comes from: book, chapter/section and page, highlighted in the PDF.

The workflow:

1. A user **uploads a textbook** (PDF).
2. The system **processes it**: parsing, OCR, cleaning, chunking and embedding.
3. The user **asks questions**, one at a time in a chat or as a **batch** (a PDF or text file full of questions).
4. Each answer comes with **citations that open the right page** of the book.

Every question can be answered in two forms (see §6.3):
- **Short form:** a direct answer the LLM writes from the book's passages, with citations.
- **Long form:** the relevant passages exactly as they appear in the book, with their section path and pages (what the system returns today).

---

## 2. Problem

- Medical textbooks are long and full of terminology. When an explanation depends on context, keyword search (Ctrl+F) isn't enough.
- General chatbots answer from general knowledge, not from the student's own textbook. They can be wrong, or right but out of step with the curriculum, and they can't point to a page.
- Students preparing for exams often have long lists of questions and want them all answered from the book, with references.
- Many textbooks are scanned PDFs with poor OCR, so the text needs cleaning before anyone can search it.

## 3. Goals and non-goals

### Goals (v1)
- Answer questions **only from the uploaded books**, with page and section citations.
- Give a **direct answer** (short form), not just the matching paragraphs, while still offering the full passages (long form).
- When the books don't contain the answer, **say so** instead of guessing.
- **Show where the information is**: open the cited page and highlight the passage.
- Answer a **batch of questions** from a single upload, with results the user can export.
- Run for users with **ordinary hardware**: no NVIDIA GPU needed on their side (see §8).

### Non-goals (v1)
- Clinical decision support or advice for patients. This is an **educational tool only**.
- Answering from general medical knowledge outside the uploaded books.
- Mobile apps.
- GraphRAG / knowledge graphs, Agentic RAG, Corrective RAG (CRAG), and retrieval over figures and images. Planned for later (§15); the v1 design should leave room for them.
- A full account system. The FastAPI backend starts as a module, and auth comes later (§9).

---

## 4. Users

| Persona | Description | Main need |
|---|---|---|
| **Student** (primary) | Medical student revising from Macedonian textbooks on a budget laptop | Fast, trustworthy answers with page references |
| **Exam preparer** | Same student with a list of 50–200 exam questions | Batch answers they can export and study from |
| **Admin / us** | Runs the system and adds books | Reliable ingestion and visibility into failures |

---

## 5. User stories

- As a student, I upload a PDF textbook and can see how far its processing has got.
- As a student, I ask a question in Macedonian and get an answer that cites the book, the section path and the pages.
- As a student, I get a **short, direct answer** to my question and can expand it to see the **full passages** from the book it came from.
- As a student, I can save a batch's answers to a file in **short form** (concise answers), **long form** (full passages from the book) or **both**.
- As a student, I click a citation and the PDF opens on that page with the relevant passage highlighted.
- As a student, I can limit a question to one book or search all my books.
- As a student, I upload a `.txt` or `.pdf` file of questions and get back a document with an answer and citations for each one.
- As a student, I upload a **photo or screenshot** of exam questions, check the questions the system read from it, and get answers to all of them.
- As a student, when the book doesn't cover my question, the system tells me so clearly instead of making something up.
- As a student, I can see the raw passages the answer was built from (a "show sources" view).

---

## 6. Functional requirements

### 6.1 Document upload and ingestion
| ID | Requirement | Status |
|---|---|---|
| ING-1 | Upload a PDF (text-based or scanned) | TBD (CLI only today) |
| ING-2 | Parse with Docling, using OCR when the text layer is missing or bad | ✅ done (`parsing/pdf_parser.py`) |
| ING-3 | Clean OCR junk, drop front matter, repair heading levels, rejoin broken lines | ✅ done (`parsing/cleaning.py`) |
| ING-4 | Structure-aware chunking that keeps the heading path and page range | ✅ done (HybridChunker, max 512 bge-m3 tokens) |
| ING-5 | Keep introductory sentences ("...се:") in the same chunk as the list they introduce | ✅ done (`attach_lead_ins`). Edge cases are noted in `ideas.txt` |
| ING-6 | **Parent-child chunks**: children of 350–500 tokens, parents of 1,500–2,500 tokens, 50–80 token overlap | ❌ todo |
| ING-7 | Store the **raw extracted text** alongside the cleaned text | ❌ todo |
| ING-8 | Store **bounding boxes** (page + coordinates) per chunk from Docling's provenance data, so passages can be highlighted | ❌ todo (only page ranges today) |
| ING-9 | Embed chunks (headings + text) with BGE-M3; store the original text separately from the text that was embedded | ✅ done (`embedding/embed.py`) |
| ING-10 | Re-processing a book replaces its old chunks in one transaction | ✅ done |
| ING-11 | Ingestion runs as a **background job** with progress reports (parsing → chunking → embedding) and clear errors | ❌ todo |
| ING-12 | Chunk metadata: `document_id`, `chunk_type`, `language`, `section_path`, `parent_id`, PDF and printed page ranges, `embedding_model`, `parser_version` (see `ideas.txt`) | 🟡 partial |

### 6.2 Retrieval
| ID | Requirement | Status |
|---|---|---|
| RET-1 | Dense vector search (BGE-M3, cosine) | ✅ done (sqlite-vec) |
| RET-2 | Keyword search with BM25 (FTS5) and a trigram index for words damaged by OCR | ✅ done |
| RET-3 | Hybrid search combining both with Reciprocal Rank Fusion | ✅ done (`database/db.py`) |
| RET-4 | Filter by book | ✅ done |
| RET-5 | 30–40 candidates from each retriever | 🟡 configurable, needs tuning |
| RET-6 | Rerank with a cross-encoder (BGE Reranker v2 M3), keep the top 5–8 | ❌ todo |
| RET-7 | Context expansion: parent section and neighbouring chunks | 🟡 neighbours done (`expand_hits`), parents todo |
| RET-8 | Deduplicate and order the context as it appears in the book | ❌ todo |
| RET-9 | Query processing: normalize terminology, detect the question type, optionally split complex questions | ❌ todo (later) |
| RET-10 | **Query rewriting (multi-query):** expand every question into the original plus **3 generated searches**, run them all and fuse the results (see §6.2.1) | ❌ todo |

#### 6.2.1 Query rewriting (multi-query)

Students phrase questions differently from the book. They use another term (Latin vs Macedonian, an abbreviation, a colloquial word), write too briefly ("анемија причини") or ask several things at once. One search then misses passages that use different words. So the user's question is **rewritten into several richer searches** before retrieval:

```
User question
   │
   ▼
LLM (small/cheap) generates 3 extra searches
   ├─ q0  original question (always kept)
   ├─ q1  paraphrase in the textbook's style and terms
   ├─ q2  terminology variant: Latin / Macedonian / English names, expanded abbreviations
   └─ q3  focused sub-question, or a broader/narrower version of the question
   │
   ▼
Hybrid search (vector + BM25) for each query, in parallel
   │
   ▼
RRF across all result lists → deduplicate → reranker (scored against the ORIGINAL question) → top 5–8
```

Example: *"Кои се причините за анемија?"* →
- q1: "етиологија и патогенеза на анемиите"
- q2: "anaemia causes — недостаток на железо, B12, хемолиза, крварење"
- q3: "класификација на анемии според причината"

| ID | Requirement |
|---|---|
| QR-1 | Generate **3 searches** per question (configurable 0–5); the original question is always one of the searches |
| QR-2 | The rewrites must not add facts. They may only rephrase, change terms or split the question. The answer is still built only from the retrieved passages |
| QR-3 | Fuse all result lists with RRF (already in `database/db.py`), then **rerank against the original question**, so the rewrites only add candidates and never change what is being answered |
| QR-4 | Run the searches in parallel; the extra time should stay under **TBD** ms (the LLM call is the main cost) |
| QR-5 | Use a small/cheap LLM for the rewrites. Without an LLM (long-form-only mode, LLM down), fall back to a **term dictionary** (abbreviations, Latin ↔ Macedonian synonyms built from the books) or to the original question alone |
| QR-6 | Show the generated searches in a "how I searched" debug view, so you can see why a passage was found |
| QR-7 | Batch mode: rewrite all questions in one LLM call to save cost |
| QR-8 | Optional later: **HyDE**. Generate a short hypothetical answer and search with it as an extra vector query (used for retrieval only, never shown or cited) |
| QR-9 | Measured on the QA dataset: recall@k with and without rewriting (§11). Keep it only if it helps |

This is the always-on, cheap version of the query rewriting that CRAG (§15.1) does only when retrieval fails, and of the question splitting the agent (§15.2) does for complex questions.

### 6.3 Answer generation

**Answer formats:**

| Format | What it is | Needs the LLM? |
|---|---|---|
| **Short form** | A direct answer written by the LLM from the retrieved passages: a few sentences or a list. It answers the question itself instead of dumping paragraphs, and every statement is cited | Yes |
| **Long form** | The top passages **exactly as they appear in the book**, in book order, each with its section path and pages. This is what `embed.py --query` produces today | No |
| **Both** | The short answer first, then the long-form passages below it as supporting evidence | Yes |

| ID | Requirement |
|---|---|
| GEN-0 | Every question can be answered in **short form**, **long form** or **both**. The UI shows the short answer with an expandable "full passages from the book" section underneath. The format is a parameter (`format=short\|long\|both`) |
| GEN-0a | Long form works **without an LLM**. It is the fallback when the LLM is unavailable or too expensive, and the mode for users who want only the book's own words |
| GEN-1 | Answer **only** from the retrieved passages, in the language of the question |
| GEN-2 | **Claim-level citations**: each statement links to the chunk(s) it is based on |
| GEN-3 | Citations show the book, section path and PDF page, and can be clicked |
| GEN-4 | An explicit **"insufficient evidence"** answer when the retrieved passages don't support an answer |
| GEN-5 | An educational-use disclaimer; refuse personal diagnosis or treatment requests |
| GEN-6 | Stream the answer token by token to the UI |
| GEN-7 | Which LLM: **TBD** (see §8.3 and §12) |

### 6.4 Batch questions
| ID | Requirement |
|---|---|
| BAT-1 | Upload questions as a `.txt` file (one per line, or numbered), a `.pdf` (an exam list, for example) **or images** (see §6.4.1) |
| BAT-2 | Split the file into individual questions and show them for review and editing before running |
| BAT-3 | Run as a background job with per-question progress, and allow cancelling |
| BAT-4 | Each result holds the question, the short answer, the long-form passages, citations and an "insufficient evidence" flag |
| BAT-5 | **Write the answers to a file.** The user chooses the content: **short form** (question → concise answer + citations, a study sheet), **long form** (question → full passages from the book with section path and pages) or **both** (short answer followed by its passages) |
| BAT-5a | File types: Markdown / PDF / DOCX (**TBD** which) and CSV (one row per question) |
| BAT-5b | A long-form-only batch runs without the LLM, so it is cheaper and faster |
| BAT-6 | A failure on one question doesn't stop the batch, and failed questions can be retried |

#### 6.4.1 Questions from images

Students often have questions as **photos or screenshots**: a phone photo of an exam sheet, a screenshot of a slide or a picture of handwritten notes. They can upload images, and the system reads the questions out of them.

| ID | Requirement |
|---|---|
| IMG-1 | Upload one or more images (JPG, PNG, WEBP; HEIC from iPhones **TBD**) in the **chat** (one question) or as a **batch** (a whole exam sheet, several pages) |
| IMG-2 | Extract the text and split it into individual questions (numbering, line breaks, "1.", "а)", ...) |
| IMG-3 | **Always show the extracted questions for review and editing** before running them. OCR mistakes in medical terms would otherwise lead to wrong searches |
| IMG-4 | Handle Macedonian Cyrillic, Latin terms and mixed text; printed text is required, handwriting is a "nice to have" |
| IMG-5 | Handle typical phone photos: skewed, rotated, shadows, low resolution. Auto-rotate and crop if needed |
| IMG-6 | Fast: extraction should take a few seconds per image (**TBD** exact target), shown with progress |
| IMG-7 | Keep the original image next to each extracted question, so the user can compare when the text looks wrong |
| IMG-8 | Images are only used to read the questions. They are **not** added to the book index |

**How to process them: TBD (we will find the fastest approach that is good enough).** Options to benchmark:

| Option | How | + | − |
|---|---|---|---|
| **A. Classic OCR** | Tesseract (has Macedonian `mkd`), EasyOCR, PaddleOCR, or the OCR engines Docling already uses | Free, local, fast on CPU, no data leaves the server | Weak on handwriting and bad photos; question splitting needs our own rules |
| **B. Vision LLM** | Send the image to a multimodal LLM and ask for "the questions as a numbered list" | Handles messy photos and handwriting, and splits the questions in the same step | Costs money per image, slower, image goes to an outside service |
| **C. Hybrid** | OCR first; fall back to the vision LLM only when OCR confidence is low or nothing is found | Cheap and fast most of the time, robust for the hard cases | Two code paths to maintain |

Measure on a small set of real images (printed sheets, screenshots, phone photos, handwriting), comparing **characters read correctly, questions split correctly, time per image and cost**. Then decide. Option C is the likely winner.

### 6.5 Locating information ("where is this in my book?")
| ID | Requirement |
|---|---|
| LOC-1 | Every citation opens the source PDF at the cited page in a viewer beside the chat |
| LOC-2 | The cited passage is **highlighted** using the stored bounding boxes (ING-8) |
| LOC-3 | Show the section path as a breadcrumb (Поглавје 1 › Патофизиологија › Анемии) |
| LOC-4 | Show both PDF page and printed page numbers when they differ |
| LOC-5 | A "find in book" mode that returns the passages without generating an answer (retrieval only) |

---

## 7. Non-functional requirements

| Area | Requirement |
|---|---|
| **Language** | Macedonian (Cyrillic) first; the design should also work for English and other languages |
| **Query latency** | First token in under **TBD** s; full answer in under **TBD** s on the target hardware |
| **Ingestion time** | A 500-page book processes in under **TBD** min on the target server. Measure on the dev machine first |
| **Accuracy** | See §11. Citations must point at text that actually supports the claim |
| **Hardware** | No NVIDIA GPU required **on the user's side** (§8) |
| **Privacy** | A user's uploaded books and questions are only visible to that user (or their group) |
| **Copyright** | Users upload books they have the right to use; processed books are **not** shared between users without the rights to do so (affects §8, option C) |
| **Portability** | The storage layer works with both SQLite and Postgres (§10) |
| **Reproducibility** | Every chunk records `embedding_model` and `parser_version`; changing either means re-embedding |

---

## 8. Central problem: where do the models run?

The current pipeline runs fast on the dev machine (an NVIDIA GPU). Users will mostly have **budget laptops, often with no NVIDIA GPU**: integrated Intel/AMD graphics or Apple Silicon. We have to decide who downloads the models and whose hardware runs them.

### 8.1 What each step costs

| Step | Model | How often | Load | Fine on CPU? |
|---|---|---|---|---|
| Parsing and OCR | Docling (layout + OCR models) | Once per book | **Very heavy** | Slow (could be hours for a scanned book) — **TBD measure** |
| Chunk embedding | BGE-M3 (~568M params, ~2.2 GB in fp32) | Once per book (thousands of chunks) | Heavy | Slow but feasible — **TBD measure** |
| Query embedding | BGE-M3 | Every question (1 short text) | Light | ✅ yes |
| Hybrid search | SQLite (sqlite-vec + FTS5) | Every question | Light | ✅ yes |
| Reranking | BGE Reranker v2 M3 (~568M) | Every question (30–40 pairs) | Medium | Probably 1–3 s — **TBD measure** |
| Answer generation | LLM | Every question | **Very heavy** | ❌ not at useful quality on budget hardware |

**Key point:** the heavy work (ingestion) happens **once per book**, and querying is light **except for the LLM**.

### 8.2 Options

**A. Hosted: everything runs on our server** *(recommended for v1)*
- The user only needs a browser. Nothing to download, and speed doesn't depend on their hardware.
- Ingestion runs as a background job on a GPU or a strong CPU. Querying works on a CPU server, and the LLM is called through an API.
- ➖ We pay for hosting and store users' books (privacy, copyright, storage costs).

**B. Local app: everything runs on the user's machine**
- Models download from Hugging Face on first run, with a progress bar (several GB), or come bundled with an installer.
- To run on any GPU: export BGE-M3 and the reranker to **ONNX** and quantize them to int8, then run them with ONNX Runtime. That uses **DirectML** on Windows (any DirectX 12 GPU: AMD, Intel, NVIDIA), **CoreML** on Mac and the CPU elsewhere. In PyTorch, pick the device automatically: `cuda` → `mps` → `cpu`.
- The LLM would still need an API, or a small local model (llama.cpp / Ollama) of lower quality.
- ➖ Ingesting a scanned book on a budget laptop could take hours, and support is hard (installers, drivers, disk space).

**C. Hybrid: books are processed centrally, queries run locally or on the server**
- Each book is ingested **once** on our hardware. The processed result is a single **SQLite file** with chunks, vectors and FTS indexes, which the client can download.
- If many students use the same textbook, it is processed only once.
- Queries are light enough for the client's CPU (query embedding, search and maybe reranking). The LLM still goes through an API.
- ➖ Raises copyright questions about distributing processed books, and only helps for shared or popular books.

### 8.3 Decision (draft)
- **v1 = Option A.** It matches the planned FastAPI + React web app and removes the client hardware problem entirely.
- Keep the pipeline **hardware-agnostic** anyway (automatic device selection, optional ONNX backend), so that B or C stays possible later.
- **LLM:** use a hosted API to start, since local generation on budget hardware isn't good enough. The provider and model are **TBD**; they need to handle Macedonian well and follow citation instructions.

---

## 9. Architecture

### 9.1 Now → v1
```
React (Vite + TS) ──HTTP/SSE──▶ FastAPI (Python)
  chat, PDF viewer (react-pdf),     ├─ ingestion jobs (Docling → cleaning → chunking → BGE-M3)
  upload, batch results             ├─ retrieval (query rewriting ×3 → hybrid + RRF → reranker → expansion)
                                    ├─ generation (LLM API, citations)
                                    └─ storage: SQLite (sqlite-vec, FTS5) + PDFs on disk
```

### 9.2 Later: inside a full app with authentication
```
React ──▶ Main app (.NET or Spring Boot: auth, users, groups, billing?)
                │  internal calls
                ▼
          MedRAG service (FastAPI, internal only, no public port)
                │
          Postgres (+ pgvector) · object storage for PDFs · job queue
```
- FastAPI becomes an **internal service/module** that only the main app calls. Auth, users and permissions live in the main app.
- Every request carries a `user_id` / `tenant_id` so retrieval only searches that user's books.

### 9.3 API (draft)
| Method | Path | Purpose |
|---|---|---|
| `POST` | `/documents` | Upload a PDF and start an ingestion job |
| `GET` | `/documents` | List books and their status |
| `GET` | `/documents/{id}/pdf` | Serve the original PDF to the viewer |
| `DELETE` | `/documents/{id}` | Delete a book and its chunks |
| `GET` | `/jobs/{id}` | Job progress (ingestion or batch) |
| `POST` | `/ask` | Ask one question with `format=short\|long\|both`; streams the answer, then the citations and passages (SSE) |
| `GET` | `/search` | Retrieval only (for "find in book" and debugging) |
| `POST` | `/batches` | Upload a question file (txt, pdf or images) and get back the parsed questions to review |
| `POST` | `/questions/extract` | Read the questions from one or more images (chat or batch); returns the text for review |
| `POST` | `/batches/{id}/run` | Run a batch |
| `GET` | `/batches/{id}/export?content=short\|long\|both&filetype=md\|pdf\|docx\|csv` | Download the results |

---

## 10. Deployment (open, with options)

### 10.1 Database
| Phase | Choice | Why |
|---|---|---|
| Dev / pilot | **SQLite** (WAL mode) + sqlite-vec + FTS5 | Already built, a single file, no server. Fine for one app instance and a few users |
| Multi-user / with the auth app | **Postgres + pgvector** + full-text search (`simple` config) + `pg_trgm` | Concurrent writes, several app instances, one database shared with the main app |

- **When to migrate:** more than one backend instance, the auth app needing a shared database, or writes conflicting.
- To make migrating cheap, keep all SQL in `database/db.py` behind one interface. `docker-compose.yml` for pgvector already exists.
- Postgres options: on the same server via Docker Compose (cheapest) or managed (Supabase, Neon and others: **TBD**, compare prices and pgvector support).

### 10.2 File storage
- v1: uploaded PDFs on the server's disk.
- Later: S3-compatible object storage (Cloudflare R2, Backblaze B2, Hetzner Object Storage: **TBD**).

### 10.3 Server / compute
| Option | Good for | Notes |
|---|---|---|
| Our own machine (+ a tunnel such as Cloudflare Tunnel) | Demos, early testing | Free and has a GPU, but isn't always online |
| University / faculty server | Pilot with real students | Worth asking: may be free and solves the data-location question |
| CPU VPS (Hetzner, DigitalOcean, OVH...) | API, frontend, search and reranking | Needs about 8–16 GB RAM to hold BGE-M3 and the reranker — **TBD** |
| GPU on demand (RunPod, Modal, Vast.ai...) | Ingestion jobs only | Pay per job; the GPU starts only when a book is uploaded |

**Suggested path**
1. **Now:** everything on the dev machine; share demos through a tunnel.
2. **Pilot:** one CPU VPS running Docker Compose (FastAPI + React build + SQLite). Ingestion goes to an on-demand GPU worker, or the dev machine acts as the worker.
3. **Production:** add the auth app and Postgres, PDFs in object storage, a proper job queue, and backups.

Prices aren't filled in yet; **compare current prices before choosing**.

---

## 11. Evaluation and success metrics

- **Custom QA dataset:** about 100–200 questions written from real textbooks (and past exam questions), each with the correct answer and the page(s) where it appears.
- **Retrieval:** recall@k / MRR — is the correct page among the top-k results?
- **Answers:** faithfulness and answer relevance (RAGAS, RAGChecker).
- **Citations:** the share of citations whose chunk actually supports the claim.
- **Refusals:** on questions the book doesn't cover, the share that correctly get "insufficient evidence".
- **Product:** query latency, ingestion time per 100 pages, batch completion rate.
- Targets: **TBD** after the first baseline run.

---

## 12. Open questions

1. Which LLM provider and model (quality in Macedonian, cost, data-retention policy)?
2. Who uploads books: each student for themselves, or an admin for a whole class? Can processed books be shared (copyright)?
3. Hosted only, or a local/offline mode as well (§8)?
4. Where to host the pilot (university server, VPS, own machine)?
5. When should SQLite be swapped for Postgres?
6. Which main app for auth: .NET or Spring Boot?
7. Export file types for batch results? How long should a short answer be (a sentence, a paragraph, or set by the user)?
8. How should images, tables and figures be handled in answers?
9. Are printed page numbers needed in v1, or are PDF page numbers enough?
10. Which advanced retrieval mode comes first after v1 (CRAG, agentic or GraphRAG), and which evaluation results would justify it (§15)?
11. GraphRAG: store the graph in SQLite/Postgres tables, or in a graph database (Neo4j)? Who pays for the LLM calls to extract entities from each book?
12. Questions from images: OCR, vision LLM or hybrid (§6.4.1)? Is handwriting needed in v1?

---

## 13. Milestones (draft)

| # | Milestone | Contents | Status |
|---|---|---|---|
| M0 | Ingestion and search core | Parsing, cleaning, chunking, BGE-M3, SQLite hybrid search, CLI | ✅ done |
| M1 | Better chunks | Raw text kept, bounding boxes, parent-child chunks, metadata fields (ING-6/7/8/12) | ⏳ |
| M2 | Answering | Long form (formatted passages, no LLM) first; then reranker, query rewriting (§6.2.1), context expansion, short-form LLM answers with citations and "insufficient evidence"; CLI first | ⏳ |
| M3 | Evaluation baseline | QA dataset + metrics from §11 | ⏳ |
| M4 | Backend | FastAPI: upload, jobs, `/ask` with streaming, `/search` | ⏳ |
| M5 | Frontend | React: chat, PDF viewer with highlighting, upload, book filter | ⏳ |
| M6 | Batch questions | Question-file parsing (txt, pdf, images), batch jobs, export | ⏳ |
| M7 | Pilot deployment | Hosting decision, Docker Compose, a few real users | ⏳ |
| M8 | Production | Auth app, Postgres, object storage, monitoring | ⏳ |
| M9 | Advanced retrieval | CRAG checks → agentic "deep" mode → GraphRAG, each only if evaluation shows a need (§15) | ⏳ |

---

## 14. Risks

| Risk | Mitigation |
|---|---|
| Bad OCR corrupts medical terminology | Keep the raw text, check headings before embedding them, trigram search, measure OCR quality per book |
| Hallucinated or wrong citations | Strict grounding prompt, claim-level citations, a citation-verification metric, an "insufficient evidence" path |
| Ingestion too slow or expensive | On-demand GPU workers; process each book once; ONNX/int8 models |
| The LLM handles Macedonian poorly | Compare candidate LLMs on the QA dataset before choosing |
| Copyright of uploaded textbooks | Books private to each user by default; terms of use; no sharing without the rights to do so |
| Users treat it as medical advice | Educational-use disclaimer and refusal rules (GEN-5) |
| SQLite limits as users grow | Migration path to Postgres already planned (§10.1) |

---

## 15. Future: advanced retrieval (GraphRAG, Agentic RAG, CRAG)

The v1 pipeline is fixed: retrieve → rerank → expand → answer. The three extensions below handle the questions that pipeline is weak at. **Rule:** add one only when the evaluation set (§11) shows a failure it would fix, then measure it against the v1 baseline. Every extension must keep the core promise: **every claim is cited to a page in the user's book**.

### 15.1 Corrective RAG (CRAG): check the evidence before answering
**Problem it solves:** retrieval sometimes returns passages that look related but don't answer the question, and the LLM then answers anyway.

**How it works here:**
1. After reranking, an **evaluator** grades the retrieved passages: *correct*, *ambiguous* or *incorrect*. The evaluator can be the reranker score with thresholds (cheap) or a small LLM judge (more accurate).
2. **Correct:** answer normally. Strip sentences from the passages that don't relate to the question, so the context sent to the LLM is shorter and cleaner.
3. **Ambiguous / incorrect:** take a **corrective action**, then grade again:
   - rewrite the query (synonyms, Latin ↔ Macedonian terms, expanded abbreviations);
   - widen the search (all of the user's books instead of one, more candidates, trigram search for OCR errors);
   - expand to the parent section.
4. If the evidence is still poor: return the **"insufficient evidence"** answer (GEN-4).

**Difference from the original CRAG paper:** the paper falls back to **web search**. Here that would break "answer only from the book", so web search is **off**. If it is ever added, it must be opt-in and clearly labelled "not from your textbook".

| ID | Requirement |
|---|---|
| CRAG-1 | Grade the evidence after reranking (thresholds first, LLM judge optional) |
| CRAG-2 | At most N corrective rounds (e.g. 2), so latency and cost stay bounded |
| CRAG-3 | Show the grade and the actions taken in a debug view ("query rewritten to ...") |
| CRAG-4 | Measured by fewer unsupported answers and more correct "insufficient evidence" replies (§11) |

**Cost:** low to medium. Best effort-to-value of the three, so it should probably come **first**.

### 15.2 Agentic RAG: the LLM plans and searches step by step
**Problem it solves:** complex questions that one search can't answer. Examples: comparisons ("разлика помеѓу хемолитична и апластична анемија"), multi-part exam questions, and "list all causes of X across the book".

**How it works here:** the LLM gets **tools** and decides itself what to call, looping until it has enough evidence:

| Tool | Does |
|---|---|
| `search(query, book?)` | Hybrid search + rerank (the v1 pipeline) |
| `get_section(section_path)` | Fetch a whole (parent) section |
| `get_neighbors(chunk_id)` | Text before and after a passage |
| `get_page(book, page)` | All text on a page |
| `list_sections(book)` | Table of contents, for navigation |
| `graph_lookup(entity)` | (once GraphRAG exists) related concepts and where they appear |

Flow: **plan** (split the question into sub-questions) → **search and read** each part → **check** that every sub-question is covered → **answer** with citations from all steps.

| ID | Requirement |
|---|---|
| AG-1 | Offered as a separate **"deep answer" mode**, not the default. It is slower and costs more |
| AG-2 | Hard limits on steps, tokens and time per question |
| AG-3 | The tools only read the user's own books (no web, no other users' data) |
| AG-4 | Show the steps in the UI ("searching for ...", "reading section ..."); every citation still points to a page |
| AG-5 | In batch mode, used only for questions marked or detected as complex |

**Cost:** high. Several LLM calls per question, latency of tens of seconds, and it needs an LLM that is good at tool calling. Worth it for comparison and multi-part questions, overkill for simple facts.

### 15.3 GraphRAG: a knowledge graph of the book
**Problem it solves:** questions that require connecting facts spread across chapters (multi-hop: "which drugs treat the conditions that cause metabolic acidosis?"), and **global** questions about the whole book ("what are the main topics of chapter 3?", "summarise everything about anemia").

**How it works here:**
1. **Structural graph (cheap, no LLM; do this first):** book → chapter → section → chunk, plus links between neighbouring chunks and **explicit cross-references** ("види поглавје 5", "табела 3.2") found with regular expressions. This partly exists already (`section_path`, `chunk_index`, `expand_hits`).
2. **Concept graph (expensive, uses an LLM):** at ingestion, an LLM extracts **entities** (disease, symptom, drug, mechanism, organ, lab value) and **relations** (*causes*, *symptom of*, *treats*, *contraindicated in*, *subtype of*) from every chunk. Each node and edge keeps the **chunk ids it came from**, so graph answers can still be cited to pages.
3. **Entity resolution:** merge spellings of the same concept (Macedonian/Latin/English names, abbreviations, OCR variants). This is the hardest part in a Macedonian corpus.
4. **Communities and summaries** (the Microsoft GraphRAG approach): cluster the graph and pre-write a summary of each cluster, for global questions.
5. **Query time:** *local search* finds the entities in the question, walks 1–2 hops, gathers the linked chunks and merges them with hybrid search results. *Global search* answers from the community summaries.
6. The keyword counting from `ideas.txt` (word frequencies per section) is a cheap first version of the concept graph and is useful for spotting key terms.

**Storage:** start with plain tables in the existing database (`entities`, `relations`, `entity_chunks`, `communities`). This works in SQLite and in Postgres; only move to Neo4j if graph queries become too complex for SQL.

| ID | Requirement |
|---|---|
| GR-1 | Structural graph: hierarchy, neighbours and cross-references stored at ingestion |
| GR-2 | Concept graph extraction is optional per book (it costs LLM calls), versioned like `parser_version` |
| GR-3 | Every node and edge links back to its source chunks and pages; no uncited graph facts in answers |
| GR-4 | A medical entity type list and relation list, fixed up front and in Macedonian |
| GR-5 | Graph view in the UI (later): see a concept, its relations and jump to the pages |
| GR-6 | Measured on a set of multi-hop and global questions added to the QA dataset |

**Cost:** high at ingestion (LLM calls for every chunk of every book), and extraction quality on Macedonian medical text is uncertain. Useful for study features too ("concept map of this chapter"), not only for answering.

### 15.4 Suggested order

| Order | Extension | Effort | When |
|---|---|---|---|
| 1 | CRAG (thresholds → query rewrite → insufficient evidence) | Low–medium | Right after M2/M3, if the evaluation shows wrong-evidence answers |
| 2 | Structural graph (GR-1) | Low | Together with parent-child chunks (ING-6) |
| 3 | Agentic "deep answer" mode | Medium–high | When comparison and multi-part questions fail in the evaluation |
| 4 | Concept graph + communities | High | When multi-hop and global questions still fail after 1–3 |

All three plug into the v1 design without redesigning it. CRAG wraps the retrieval step, the agent calls the same retrieval functions as tools, and GraphRAG adds tables plus one more retriever whose results are merged with RRF.

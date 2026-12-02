# Documentation

## Documentation after every commit

* Commit ---> (Marko)
    
    * pdf parser works and has hierarchical parsing, ocr is disabled as pdf has selectable text
    * In terms of performance it successfully parsed an almost 300MB pdf in 32 seconds, after loading the models

* Commit ---> (Claude) cleaning, chunking and database schema

    * Fixed `pdf_parser.py`
        * output files were always called `finito.md`, now they are named after the pdf
        * `DocumentConverter` was created twice, now once
        * file paths can be passed on the command line
    * Added `cleaning.py` (Docling's output was not good enough to embed directly)
    * Added HybridChunker to `pdf_parser.py`, outputs chunks ready for embedding
    * Added `database/init/01_schema.sql` (tables, indexes, neighbour-expansion function)
    * Result on `full.pdf` (205 pages): 697 chunks, median 384 tokens, max 534, ~45s

* Commit ---> (Claude) Postgres -> SQLite

    * Replaced Postgres + pgvector (Docker) with one SQLite file: `database/medrag.db`
    * Added `database/schema.sql` and `database/db.py` (connect, transaction, vector_search, expand_hits)
    * `embedding/embed.py` now uses SQLite; removed `psycopg`, `pgvector`, `python-dotenv` from `requerments.txt`
    * Both books embedded: 1035 chunks, ~20s on GPU, 17 MB database

## Workflow

Only `pdf_parser.py` is run. `cleaning.py` is a module that `pdf_parser.py` imports and calls.

```
python parsing/pdf_parser.py example_pdfs/full.pdf [more.pdf ...]
│
├─ 1. Parse    Docling: PDF -> DoclingDocument (headings, paragraphs, lists, tables, page numbers)
├─ 2. Clean    cleaning.clean_document(document)       -- fixes the document in place
├─ 3. Chunk    PDFParser.chunk()                       -- HybridChunker + attach_lead_ins()
└─ 4. Save     example_pdfs/parsed/
                 <name>.json          cleaned DoclingDocument (re-chunk without re-parsing)
                 <name>.md            readable copy, for checking the cleaning
                 <name>.chunks.jsonl  one chunk per line, input for the embedding step

Not built yet:
5. Embed + load   read <name>.chunks.jsonl -> embed `embed_text` with bge-m3 -> INSERT into `chunks`
6. Query          embed question -> vector + keyword search -> top chunk ids
                  -> SELECT * FROM expand_hits(ids) -> passages with neighbours -> LLM
```

Re-chunk without re-parsing (only when chunk size / lead-in rule changes):

```python
PDFParser(max_tokens=400).rechunk("example_pdfs/parsed/full.json")
```

If `cleaning.py` changes, the pdf has to be parsed again, because cleaning runs on the parsed document.

## Problems found in the parsed book

The pdf's text layer comes from an old OCR, so Docling's markdown (`finito.md`) had:

* heading hierarchy almost flat (250 of 345 headings were `#####`)
* chapter numbers split from titles (`Поглавје 2.` / `ПАТОФИЗИОЛОГИЈА НА ...`) and misread (`Поглавје Ч.` = 4, `Поглавје б.` = 6)
* Roman numerals misread: I -> `Т` / `Г` / `1`, II -> `П` / `Пп` / `ЦП`, III -> `Ш` / `ШЕ`, IV -> `Ту` / `Ти` / `Ју`, V -> `У`, VI -> `ЧТ`
* junk text and junk headings OCR'd out of figures (`ј`, `АА ѓе јдоеје`, ...)
* front matter (authors, table of contents) before chapter 1
* list items detected as headings (`" имунолошки механизми -`)
* paragraphs cut in two at page breaks
* letter swaps from OCR: п -> ц (`хицер...` 110x), italic т -> ш (`срцешо`, `клешки`)
  * **NOT fixed** -- they are in the pdf's text layer. Vector search mostly copes; keyword search will miss
    them, which is why the schema has a trigram (`pg_trgm`) index. Fixing would need re-OCR
    (`do_ocr=True` + full-page OCR) or an LLM correction pass.

## cleaning.py

`clean_document(doc)` changes the DoclingDocument in place and returns counts of what it changed.
All rules are heuristics tuned on this book; the regex patterns are at the top of the file. For a new
book, run it and check the headings in `<name>.md`.

* **Front matter**: everything before the first `Поглавје` heading is dropped
* **Junk text**: paragraphs with fewer than 4 letters, or short (< 300 chars) paragraphs with too many
  garbage tokens, are dropped. `junk_score()` counts 1-2 letter tokens that are not Macedonian
  function words (`на`, `и`, `во`, ...) plus case flips inside words (`СриВ`). Numbers don't count as junk.
  List items are never dropped.
* **Junk headings**: same score, stricter threshold. Numbered headings (`1.`, `А.`, `а)`, `Поглавје`) are never dropped.
* **Heading merge**: `Поглавје 2.` + next heading -> one heading; a heading ending in a preposition
  (`Хемодинамски нарушувања при` + `МИТРАЛНА СТЕНОЗА`) is joined with the next one
* **Bullets on headings**: a bullet in front of a real heading is removed (`- 1.2. Респираторна ацидоза`,
  `жх Тубулоинтерстициски ...`). If what is left starts lowercase, it is a list item, not a heading,
  and is turned back into text.
* **Heading levels** (Docling's were wrong):

  | pattern                                  | level |
  |------------------------------------------|-------|
  | `Поглавје N`                             | 1     |
  | Roman numeral (incl. OCR misreads)       | 2     |
  | `А.` / `Б.`                              | 3     |
  | `1.` / `7.1.` / `7.1.1.`                 | 4 / 5 / 6 |
  | `а)` / `б)`                              | 5     |
  | unnumbered heading                       | one below the last numbered heading |
  | captions (`Сл.1.`) and lead-ins ending in `:` | 6 (deepest, so they never become a parent) |

* **Empty formulas** (`<!-- formula-not-decoded -->`) are dropped
* **Page-break paragraphs**: a paragraph that doesn't end in punctuation, followed by one that starts
  lowercase, are joined into one. Words hyphenated across the break are rejoined. The joined paragraph
  keeps both pages. Never joins across a heading.

## Chunking (pdf_parser.py)

* `HybridChunker` with the **bge-m3 tokenizer** (`EMBED_MODEL`), `MAX_TOKENS = 512`, `merge_peers=True`
  * the tokenizer must match the embedding model, so if the model changes, change `EMBED_MODEL` too
  * splits by section; merges small neighbouring chunks under the same headings; splits paragraphs
    that are too long; tables are written as `row, column = value` text
* `attach_lead_ins()`: if a chunk ends with a sentence introducing a list (`Главни причини ... се:`) and
  the next chunk is in the same section or a sub-section, the sentence is copied to the start of the
  next chunk. If the sentence is the whole chunk, it is moved and the empty chunk is dropped.
* Each line of `<name>.chunks.jsonl`:

  | field                     | meaning                                                   |
  |---------------------------|-----------------------------------------------------------|
  | `source`                  | pdf file name                                             |
  | `chunk_index`             | order in the book (used to fetch neighbours)              |
  | `headings`                | breadcrumb, e.g. `["Поглавје 2. ...", "Пп СРЦЕВА СЛАБОСТ ..."]` |
  | `page_start`, `page_end`  | pages, for citations                                      |
  | `text`                    | shown to the user / given to the LLM                      |
  | `embed_text`              | headings (one per line) + text -- **this is what gets embedded** |
  | `n_tokens`                | bge-m3 tokens of `embed_text`                             |

* Chunk quality on `full.pdf`:

  | check                              | before fixes | after |
  |------------------------------------|--------------|-------|
  | chunks starting mid-sentence       | 97           | 14 (long paragraphs split at the token limit) |
  | chunks that are only a lead-in     | 15           | 3     |
  | leftover junk lines                | -            | 16 of 2368 |

## Database (database/schema.sql, database/db.py)

One SQLite file, `database/medrag.db` (set `MEDRAG_DB` to use another path). No server, no Docker.
`db.connect()` loads `sqlite-vec`, turns on foreign keys + WAL and applies `schema.sql` every time
(all statements are `IF NOT EXISTS`). To start over, delete `medrag.db` and re-run `embed.py`.
`.gitignore` has `database/*` with exceptions for `schema.sql` and `db.py`, so the `.db` file is not committed.

* `documents` (id, source, title)
* `chunks` -- same fields as the jsonl (`headings` stored as a JSON array), plus `model`;
  unique `(document_id, chunk_index)`
* `vec_chunks` -- sqlite-vec `vec0` table, `rowid` = `chunks.id`, `embedding float[1024]` (bge-m3, change
  if the model changes), cosine distance, `document_id` metadata column for per-book filtering.
  Exact (brute-force) search -- a few ms for thousands of chunks, no HNSW index needed at this size.
* `chunks_fts` -- FTS5 over `text`, `unicode61` tokenizer (no stemming), ranked with `bm25()`
* `chunks_trgm` -- FTS5 `trigram` tokenizer, substring matches for OCR-damaged words (replaces pg_trgm)
* triggers keep `vec_chunks`, `chunks_fts`, `chunks_trgm` in sync on insert/update/delete, including
  `ON DELETE CASCADE` from `documents`
* `db.vector_search(conn, query_vector, k=5, document_id=None)` -> `[(chunk_id, distance), ...]`
* `db.keyword_search(conn, question, k=30, document_id=None)` -> `[(chunk_id, bm25), ...]` (lower = better).
  `fts_query()` turns the question into a safe FTS5 query: drops Macedonian stopwords, quotes every word
  (so `OR`/`NOT`/`*` typed by a user can't break the query) and ORs them. Default: **whole words**
  (`анемија` does not match `анемии`). `prefix=True` / `--prefix`: words of 6+ letters lose their last
  3 letters and match as a prefix (`"анем"*`), a crude stand-in for a Macedonian stemmer.
* `db.hybrid_search(conn, question, query_vector, k=5, candidates=30, document_id=None)` -- vector top 30
  + BM25 top 30, fused with Reciprocal Rank Fusion (`rrf()`, k=60, uses ranks only) -> `[(chunk_id, rrf_score), ...]`
* `db.expand_hits(conn, hit_ids, win=1)` -- give it the retrieved chunk ids (best first), it returns
  each hit joined with its neighbours (`chunk_index ± win`) as one passage (dict with rank, page range,
  headings, text). Overlapping / adjacent windows are merged so no text is repeated. Ordered by best hit.
  Neighbours can cross into the next section.

  ```python
  from database.db import connect, expand_hits
  conn = connect()
  expand_hits(conn, [412, 87, 413])      # ±1 neighbour
  expand_hits(conn, [412, 87, 413], 2)   # ±2
  conn.execute("SELECT rowid, bm25(chunks_fts) FROM chunks_fts WHERE chunks_fts MATCH ? "
               "ORDER BY bm25(chunks_fts) LIMIT 30", ("анемија",))   # keyword search
  ```

## Planned retrieval (not built yet)

* embedding model: start with `BAAI/bge-m3` (multilingual, 1024 dims). Compare against
  Qwen3-Embedding-4B/8B on 30-50 real Macedonian questions before switching. Qwen3-8B outputs 4096
  dims -- change `float[1024]` in `vec_chunks` (and re-embed), or truncate it to 1024.
* hybrid search: **done** (vector + BM25 + RRF, `embed.py --query ... --mode hybrid|vector|keyword`).
  `--query` searches only `full.pdf` by default (`DEFAULT_BOOK` in `embed.py`; `--book all` for every book).
  Could add `chunks_trgm` as a third ranking for OCR-damaged words.
* rerank top ~30 with `bge-reranker-v2-m3`, give the top 5-8 (expanded with `expand_hits`) to the LLM
* `requerments.txt` still has `chromadb` -- unused, can be removed



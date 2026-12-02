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
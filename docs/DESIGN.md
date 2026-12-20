# Notra — Architecture & Design Notes

**Notra** is a student notes search application built around a single guarantee:
> *"Find the explanation in my notes and show me where it came from."*

## Core Design Decisions

### 1. Immutable Versions & Atomic Index Generations
- Uploading a new PDF creates a `Document`, a `DocumentVersion` (version 1), an `IndexGeneration` (status `pending`), and a durable `Job`.
- Replacing a document creates a new immutable `DocumentVersion` (version N+1) and a new `IndexGeneration`. The previous generation remains `active` and searchable until the new generation finishes extracting, chunking, and embedding, at which point it is promoted to `active` atomically in a single transaction and the old generation is marked `superseded`.
- Source references always carry `(document_id, document_version_id, generation_id, chunk_id, page_index, page_number, page_label)` so links never silently shift to a different version or page.
- Deleting a document sets `deleted_at` immediately, excludes it from all retrieval and file-streaming queries, invalidates matching cache entries, and prevents any in-flight stale worker from publishing a generation for it.

### 2. Page Numbering & Canonical Text Offsets
- `page_index`: 0-based physical PDF page index (`0 .. N-1`).
- `page_number`: `page_index + 1` (1-based physical page passed to PDF.js).
- `page_label`: optional PDF label from `page.get_label()` (e.g., `"i"`, `"ii"`, `"1"`). When `page_label` differs from `str(page_number)`, both are returned and displayed so cover pages never shift citations.
- **Character-offset convention**: `canonical_text` is the unmodified extracted page text preserving indentation and code punctuation, using `\n` line endings. Every chunk stores `[char_start, char_end)` as 0-based Python slice indices into `page.canonical_text`, computed *before* lowercasing, whitespace normalization, or prepending heading context.
- **Heading context**: Detected headings are stored separately in `chunk.heading_context`. When building embedding or lexical representations, headings are prepended as context only—never merged into the quoted source span.

### 3. Hybrid Search Pipeline (Smart Search)
1. **Eligible corpus filter**: Every SQL query filters by `user_id`, optional `course_id`/`document_id`, `document.deleted_at IS NULL`, and `index_generation.status = 'active'`.
2. **Lexical retrieval**: PostgreSQL `tsvector` + `ts_rank_cd` (not BM25) over two configurations:
   - `english` for prose with weighted fields (`A`: document title, `B`: heading context, `C`: normalized body).
   - `simple` for technical terms/identifiers (preserving non-stemmed tokens).
   - Fetch up to 40 from each, fuse via RRF (`k=60`), retain top 40 unique chunks.
   - Controlled fallback: if strict `plainto_tsquery` returns 0 hits for a long natural-language question, retry with an OR-of-content-terms query while preserving explicit quoted phrases and code literals.
3. **Semantic retrieval**: `BAAI/bge-small-en-v1.5` (384-dim, L2-normalized). Query uses the documented BGE instruction prefix (`"Represent this sentence for searching relevant passages: "`); passages are embedded without the prefix. Exact pgvector cosine distance (`<=>`), top 40 eligible chunks.
4. **Reciprocal Rank Fusion (RRF)**: `score = sum(1 / (60 + rank))` over lexical and semantic lists, deduplicated by `chunk_id`, capped at 2 chunks per page, keeping top 30 candidates.
5. **AI Reranking**: `cross-encoder/ms-marco-MiniLM-L6-v2` scores `(query, passage_with_context)` pairs in batches, respecting the 512-token limit by budgeting query tokens first and selecting a match-centered window if needed so relevant text is never silently truncated.
6. **Page grouping**: Group reranked chunks by `(document_version_id, page_index)`, return up to 5 distinct pages with deterministic tie-breaking.

### 4. Exact-Phrase & Technical-Literal Search
- Runs directly against authorized `Page`/`Chunk` text without stemming or embeddings.
- Default mode: case- and whitespace-normalized literal substring match preserving punctuation (`O(log n)`, `x == 0`).
- Case-sensitive mode: exact literal match on `canonical_text` (`BFS` vs `bfs`, `x == 0` vs `x = 0`).
- Escapes SQL `LIKE` wildcards (`%`, `_`, `\`).

### 5. Durable Worker & Degraded Mode
- Jobs are claimed with `SELECT ... FOR UPDATE SKIP LOCKED` and a time-bounded lease (`lease_expires_at`).
- Extraction and model inference execute *outside* database transactions; progress counters (`processed_pages`, `total_pages`, `processed_chunks`) are updated per stage.
- If semantic or reranker models are unavailable at query time, Smart Search degrades cleanly to available lexical/fused results with `degraded_mode: true` and an explicit reason.

### 6. Explicit Limitations & Future Work
- **Supported in v1**: English, digitally generated PDFs with extractable text.
- **Future work (not implemented in v1)**: OCR for scanned PDFs, handwriting recognition, and LLM-generated conversational answers.

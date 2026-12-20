# Notra

**Local-first hybrid AI search for college lecture notes.**

> *"Find the explanation in my notes and show me where it came from."*

Notra runs **100% locally on your laptop**—no cloud bills, no external AI API keys, and your notes never leave your computer. Drop in PDFs, PowerPoint decks (`.pptx`), or Markdown notes (`.md`), search by natural-language question or exact technical phrase, and jump straight to the exact highlighted page.

---

## Key Features

* **Hybrid AI Search (100% Local CPU)**
  * **Lexical:** PostgreSQL Full-Text Search (`english` + `simple` weighted `tsvector` + `ts_rank_cd`).
  * **Semantic:** `BAAI/bge-small-en-v1.5` (384-dim normalized embeddings) + `pgvector` cosine search.
  * **Fusion & Reranking:** Reciprocal Rank Fusion (`k=60`) → `cross-encoder/ms-marco-MiniLM-L6-v2` reranker.
  * **Exact Phrase Mode:** Punctuation-preserving literal matching (`O(log n)`, `x == 0` vs `x = 0`) with optional case sensitivity.
* **Native Desktop PDF & Slide Experience (Electron + PDF.js)**
  * Continuous smooth scrolling with lazy rendering for 400+ page textbooks.
  * Selectable & copyable PDF text layer, emerald keyword highlighting on the page, and **`⌘F`** in-document find.
  * **`⌘K`** global quick search from anywhere in the app.
  * **Related Pages** strip at the bottom of the viewer powered by `pgvector` embeddings.
* **Built for College Courses**
  * Course sidebar with drag-and-drop PDF/PPTX/MD upload directly onto any course.
  * Automatic semantic **Topics Covered** tags per document.
  * **Pinned Notes** per course for exam review.
  * **Mock Midterm / Final Generator:** Drop in past exam PDFs (and optional separate solution keys) to generate a clean printable **Mock Exam PDF** and a separate **Answer Key PDF** enriched with citations from your course notes.
  * **Native macOS Apple Vision OCR:** Automatically OCRs scanned PDFs and handwritten iPad notes offline on macOS.

---

## Quick Start

### Option 1: MacBook / Desktop App (Recommended)

**Prerequisites:** Python 3.12+, Node.js 20+, and PostgreSQL with `pgvector` (on macOS: `brew install postgresql@18 pgvector`).

```bash
git clone https://github.com/antiqstav/notra.git
cd notra
chmod +x setup.sh
./setup.sh
```

Then launch the native Electron app:

```bash
./Launch\ Notra.command
# or:
npm --prefix desktop start
```

> On first launch, Notra downloads the two pinned open-source Hugging Face models (~225 MB total) once and caches them locally in `~/.cache/huggingface/hub/`. After that, everything works completely offline.

### Option 2: Docker Compose (Web App)

```bash
docker compose up --build
```

* Frontend UI: `http://localhost:5173`
* Backend API & OpenAPI docs: `http://localhost:8000/docs`

---

## Architecture & Evaluation

* **Architecture & design decisions:** [`docs/DESIGN.md`](docs/DESIGN.md)
* **44-query evaluation report** (`lexical_only` vs `semantic_only` vs `hybrid_no_rerank` vs `hybrid_rerank`): [`eval/EVALUATION_REPORT.md`](eval/EVALUATION_REPORT.md)
* **Run tests:**
  ```bash
  PYTHONPATH=backend backend/.venv/bin/pytest -v backend/tests/
  ```
* **Generate demo corpus & run evaluation:**
  ```bash
  backend/.venv/bin/python backend/scripts/generate_demo_corpus.py
  backend/.venv/bin/python eval/run_eval.py
  ```

## License

MIT — see [`LICENSE`](LICENSE).

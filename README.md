# Notra

**100% local-first AI study workspace for college students.**

> *"Add your notes as the semester goes on, generate professor-faithful study guides, cheat sheets, and mock exams, and paste any problem you're stuck on to see where it's explained in your notes."*

Notra runs **completely locally on your MacBook**—no cloud accounts, no subscriptions, no API keys, and your notes never leave your laptop.

---

## Core Exam Study Workflow

1. **Collect Course Notes All Semester**
   * Upload **PDFs**, **photos/scans** (`.png`, `.jpg`, `.jpeg`, `.webp`, `.heic` — auto-converted to PDF + offline **macOS Apple Vision OCR**), or **`.zip` archives** (automatically unpacked into individual indexed notes).
   * Drag & drop directly onto any course in the sidebar or the course upload dropzone.
   * Sortable notes table (natural alphanumeric order, topics covered, upload date), inline note rename, quick title/topic filter, clickable semantic topic tags, and failed-index retry.
2. **Generate Study Guides & 1-Sheet Cheat Sheets**
   * Build a clean printable **Study Guide** (multi-page) or **Cheat Sheet** (dense 2-column, strictly ≤ 2 PDF pages = 1 sheet front & back) from your uploaded course notes.
   * Attach optional **professor midterm/final review sheets** (PDF or photo) right alongside your notes.
   * Publication-grade math rendering with real superscripts/subscripts and crisp 4× vector SVG stacked fractions (`d/dx`, `(f(x+h)-f(x))/h`, etc.).
   * Preview generated PDFs right inside Notra or download with desktop notifications & `Show in Finder` toasts.
3. **Generate a Mock Midterm or Final + Separate Answer Key**
   * Drop in **at least 2 previous exams** (and optional separate solution keys) so Notra generates a matching **Mock Exam PDF** and separate **Answer Key PDF** grounded in your course notes.
4. **Local AI Tutor (`notra-tutor`) with Streaming, Follow-Ups, SymPy & Vision**
   * Paste any multi-line exam question (and optionally your own attempt) into the central search bar.
   * **Full-page hybrid retrieval:** PostgreSQL FTS (`english` + `simple`) + `BAAI/bge-small-en-v1.5` (`pgvector`) + `cross-encoder/ms-marco-MiniLM-L6-v2` finds the exact pages in your notes and feeds the **full matched pages** to the local tutor.
   * **Live streaming & follow-up threads:** Matched note pages appear immediately while the answer streams live token-by-token, followed by an inline follow-up bar (`"explain step 2 slower"`, `"give me a similar problem"`).
   * **Local `SymPy` math verifier:** Automatically checks derivatives, integrals, limits, equations, factoring, and algebraic equivalence of your attempted answer (`✓ Math verified`).
   * **Switch local models in Settings → Local AI:** Choose between **`notra-tutor` (Qwen2.5 3B)**, **`phi4-mini` (3.8B STEM)**, or **`gemma3:4b` (4B Vision)**—which inspects rendered PDF page images directly for graphs, diagrams, and handwritten math.
5. **Continuous-Scroll Full-Page PDF Viewer & Themes**
   * Smooth mouse-scroll viewer with lazy page rendering, selectable/copyable text layer, jump-to-page input, fit-to-width zoom, and theme-matched highlights.
   * **9 curated themes** (Obsidian Green, Emerald Night, Sage Green, Amber Orange, Violet Purple, Cobalt Blue, Crimson Red, White on Black, Paper Light) plus an independent **High Contrast Mode** toggle.

---

## Quick Start (macOS / Apple Silicon)

**Prerequisites:** Python 3.12+, Node.js 20+, PostgreSQL 18 + `pgvector`, and Ollama:

```bash
brew install postgresql@18 pgvector ollama
```

Clone and run setup:

```bash
git clone https://github.com/antiqstav/notra.git
cd notra
chmod +x setup.sh
./setup.sh
```

Create the default local `notra-tutor` model in Ollama (runs comfortably on 8 GB Macs):

```bash
ollama serve &
ollama pull qwen2.5:3b
ollama create notra-tutor -f backend/llm/Modelfile
```

Build and install the standalone **`Notra.app`** macOS bundle (and `.dmg`):

```bash
npm --prefix desktop run build:mac
ditto desktop/dist/mac-arm64/Notra.app /Applications/Notra.app
open -a Notra
```

Or launch directly via `./Launch\ Notra.command`.

> On first search/upload, Notra downloads the two pinned open-source Hugging Face retrieval models (~225 MB total) once into `~/.cache/huggingface/hub/`. After that, everything runs 100% offline.

---

## Architecture & Tests

* **Architecture & design decisions:** [`docs/DESIGN.md`](docs/DESIGN.md)
* **44-query retrieval evaluation report:** [`eval/EVALUATION_REPORT.md`](eval/EVALUATION_REPORT.md)
* **Run backend tests:**
  ```bash
  PYTHONPATH=backend backend/.venv/bin/pytest -v backend/tests/
  ```

## License

MIT — see [`LICENSE`](LICENSE).

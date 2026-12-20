# Notra

**Your private, 100% local AI study app for Mac.**

Add lecture notes all semester, generate professor-faithful **Study Guides**, **1-sheet Cheat Sheets**, and **Mock Exams**, and paste any problem you're stuck on to see where it's explained in your notes—completely offline with **no accounts, no subscriptions, and no API keys**.

---

## Install Notra on Mac (1 Step)

Open **Terminal** on your Mac (press `⌘ Space`, type `Terminal`, press **Enter**), paste this single line, and press **Enter**:

```bash
curl -fsSL https://raw.githubusercontent.com/antiqstav/notra/main/install.sh | bash
```

That's it! The installer automatically sets everything up (including the free local AI tutor) and installs **Notra** straight into your **Applications** folder.

> **Tip:** If your Mac asks for your login password once during setup, type it and press **Enter** (macOS hides the characters while typing—that's normal). Setup takes about 3–5 minutes the very first time, and **Notra** opens automatically when finished. Next time, just press `⌘ Space` and type **`Notra`**.

### Alternative: Shareable `.dmg` App Installer
If someone sent you **`Notra-1.0.0-arm64.dmg`** directly:
1. Open the `.dmg` and drag **Notra** into **Applications**.
2. Open **Notra** (if macOS asks on first open, right-click **Notra** → **Open**).
3. Click **Set Up Notra** on the Welcome screen—everything sets up automatically inside the app.

---

## What Notra Does

1. **Collect Course Notes All Semester**
   * Drop in **PDFs**, **photos/scans** (`.png`, `.jpg`, `.jpeg`, `.webp`, `.heic` — auto-converted to PDF with offline **macOS Apple Vision OCR**), or **`.zip` bundles** (automatically unpacked into individual notes).
   * Sort notes by name (natural order: Lecture 1 → Lecture 10), topics covered, or upload date; rename notes inline; filter by title or click any semantic topic tag.
2. **Build Study Guides & 1-Sheet Cheat Sheets**
   * Generate a clean printable **Study Guide** or dense 2-column **Cheat Sheet** (≤ 2 PDF pages = 1 sheet front & back), optionally adding your professor's midterm/final review sheets.
   * Crisp math rendering with real superscripts/subscripts and vector stacked fractions (`d/dx`, `(f(x+h)-f(x))/h`), in-app PDF preview, and macOS completion notifications.
3. **Generate Mock Midterms / Finals + Answer Keys**
   * Drop in at least **2 previous exams** (and optional separate solution keys) to generate a printable **Mock Exam PDF** and separate **Answer Key PDF** matching your professor's style.
4. **Ask Any Question — Grounded in Your Full Notes**
   * Paste multi-line exam questions (and optionally your own attempted answer) into the central search bar.
   * **Full-page search + live streaming:** Matched note pages appear immediately while the local tutor streams the answer live, with an inline **follow-up thread** (*"explain step 2 slower"*, *"give me a similar problem"*).
   * **Built-in `SymPy` math verifier (`✓ Math verified`):** Symbolically checks derivatives, integrals, limits, equations, and whether your attempted answer is algebraically equivalent.
   * **Switch local models in Settings → Local AI:** Choose between **`notra-tutor` (Qwen2.5 3B)**, **`phi4-mini` (3.8B STEM)**, or **`gemma3:4b` (4B Vision)**—which sees graphs, diagrams, and handwritten equations directly on your PDF pages.
5. **Personalize Your Workspace**
   * **9 themes** (Obsidian Green, Emerald Night, Sage Green, Amber Orange, Violet Purple, Cobalt Blue, Crimson Red, White on Black, Paper Light) + **High Contrast Mode**.

---

<details>
<summary><strong>For Developers (Manual Setup & Tests)</strong></summary>

```bash
git clone https://github.com/antiqstav/notra.git
cd notra
chmod +x setup.sh
./setup.sh

# Build standalone macOS Notra.app + shareable .dmg:
npm --prefix desktop run build:mac

# Run backend unit tests:
PYTHONPATH=backend backend/.venv/bin/pytest -v backend/tests/
```

* Architecture & design decisions: [`docs/DESIGN.md`](docs/DESIGN.md)
* 44-query retrieval evaluation report: [`eval/EVALUATION_REPORT.md`](eval/EVALUATION_REPORT.md)

</details>

## License

MIT — see [`LICENSE`](LICENSE).

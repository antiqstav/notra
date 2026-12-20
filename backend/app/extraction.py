from dataclasses import dataclass, field
from pathlib import Path
import re
import statistics
import xml.etree.ElementTree as ET
import zipfile

import fitz  # PyMuPDF

from app.ocr.macos_vision import ocr_pdf_page


_WHITESPACE_RE = re.compile(r"\s+")


def normalize_search_text(text: str) -> str:
    """Normalize prose/search text: lowercase + collapse whitespace, preserving punctuation."""
    return _WHITESPACE_RE.sub(" ", text).strip().lower()


@dataclass
class ExtractedBlock:
    text: str
    char_start: int
    char_end: int
    is_heading: bool
    column_index: int


@dataclass
class ExtractedPage:
    page_index: int
    page_number: int
    page_label: str | None
    canonical_text: str
    normalized_text: str
    char_count: int
    extraction_status: str  # ok | empty | poor | failed
    extraction_warning: str | None
    blocks: list[ExtractedBlock] = field(default_factory=list)


def _detect_columns(text_blocks: list[dict], page_width: float) -> list[tuple[int, dict]]:
    """
    Keep multi-column PDFs from merging unrelated horizontal lines.
    Uses a simple two-column heuristic when blocks cluster clearly on left vs right halves.
    """
    if len(text_blocks) < 4 or page_width <= 0:
        return [(0, b) for b in sorted(text_blocks, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))]

    mid = page_width * 0.5
    left = [b for b in text_blocks if b["bbox"][2] <= mid + page_width * 0.04]
    right = [b for b in text_blocks if b["bbox"][0] >= mid - page_width * 0.04]
    spanning = [b for b in text_blocks if b not in left and b not in right]

    if len(left) >= 2 and len(right) >= 2:
        ordered: list[tuple[int, dict]] = []
        # Spanning headers at top first
        top_span = sorted([b for b in spanning if b["bbox"][1] < page_width * 0.25], key=lambda b: b["bbox"][1])
        bottom_span = sorted([b for b in spanning if b not in top_span], key=lambda b: b["bbox"][1])
        ordered.extend((0, b) for b in top_span)
        ordered.extend((1, b) for b in sorted(left, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1))))
        ordered.extend((2, b) for b in sorted(right, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1))))
        ordered.extend((0, b) for b in bottom_span)
        return ordered

    return [(0, b) for b in sorted(text_blocks, key=lambda b: (round(b["bbox"][1], 1), round(b["bbox"][0], 1)))]


def _extract_block_text_preserving_indent(block: dict) -> tuple[str, float, bool]:
    """
    Extract text from a PyMuPDF dict block while preserving relative line indentation
    (useful for code blocks) and returning (text, avg_font_size, mostly_bold).
    """
    lines_out: list[str] = []
    font_sizes: list[float] = []
    bold_chars = 0
    total_chars = 0

    lines = block.get("lines", [])
    if not lines:
        return "", 0.0, False

    min_x = min((ln["bbox"][0] for ln in lines if ln.get("spans")), default=0.0)

    for ln in lines:
        spans = ln.get("spans", [])
        if not spans:
            continue
        line_x = ln["bbox"][0]
        indent_spaces = max(0, int(round((line_x - min_x) / 4.5)))
        # Cap accidental huge indentation from layout quirks
        indent = " " * min(indent_spaces, 16)

        pieces: list[str] = []
        for sp in spans:
            txt = sp.get("text", "")
            if not txt:
                continue
            pieces.append(txt)
            sz = float(sp.get("size", 0.0))
            if sz > 0:
                font_sizes.append(sz)
            flags = int(sp.get("flags", 0))
            font_name = str(sp.get("font", "")).lower()
            is_bold = bool(flags & 16) or ("bold" in font_name) or ("semibold" in font_name)
            total_chars += len(txt.strip())
            if is_bold:
                bold_chars += len(txt.strip())

        raw_line = "".join(pieces).rstrip()
        if raw_line:
            lines_out.append(f"{indent}{raw_line}")

    text = "\n".join(lines_out)
    avg_size = statistics.mean(font_sizes) if font_sizes else 0.0
    mostly_bold = total_chars > 0 and (bold_chars / total_chars) >= 0.75
    return text, avg_size, mostly_bold


def extract_pdf_pages(pdf_path: Path) -> list[ExtractedPage]:
    """
    Extract every page of a PDF independently with strict page-number traceability.

    Offset convention:
      - `canonical_text` joins extracted blocks on the page with `\n\n`, using `\n` line endings.
      - Each `ExtractedBlock` has 0-based `[char_start, char_end)` slice indices into `canonical_text`.
    """
    pages: list[ExtractedPage] = []
    with fitz.open(pdf_path) as doc:
        for page_index in range(len(doc)):
            page = doc[page_index]
            page_number = page_index + 1
            raw_label = page.get_label()
            page_label = raw_label.strip() if raw_label and raw_label.strip() else None

            try:
                page_dict = page.get_text("dict")
                raw_blocks = page_dict.get("blocks", [])
                text_blocks = [b for b in raw_blocks if b.get("type") == 0 and b.get("lines")]
                image_blocks = [b for b in raw_blocks if b.get("type") == 1]

                ordered_blocks = _detect_columns(text_blocks, float(page.rect.width))

                prelim: list[tuple[int, str, float, bool]] = []
                all_sizes: list[float] = []
                for col_idx, b in ordered_blocks:
                    txt, avg_sz, mostly_bold = _extract_block_text_preserving_indent(b)
                    if txt.strip():
                        prelim.append((col_idx, txt, avg_sz, mostly_bold))
                        if avg_sz > 0:
                            all_sizes.append(avg_sz)

                median_size = statistics.median(all_sizes) if all_sizes else 11.0

                canonical_parts: list[str] = []
                extracted_blocks: list[ExtractedBlock] = []
                cursor = 0

                for idx, (col_idx, txt, avg_sz, mostly_bold) in enumerate(prelim):
                    if idx > 0:
                        canonical_parts.append("\n\n")
                        cursor += 2
                    start = cursor
                    canonical_parts.append(txt)
                    cursor += len(txt)
                    end = cursor

                    stripped = txt.strip()
                    is_short = len(stripped) <= 140 and stripped.count("\n") <= 1
                    is_heading = is_short and (
                        avg_sz >= median_size * 1.18
                        or (mostly_bold and avg_sz >= median_size * 0.98 and not stripped.endswith("."))
                    )
                    extracted_blocks.append(
                        ExtractedBlock(
                            text=txt,
                            char_start=start,
                            char_end=end,
                            is_heading=is_heading,
                            column_index=col_idx,
                        )
                    )

                canonical_text = "".join(canonical_parts)
                normalized_text = normalize_search_text(canonical_text)
                char_count = len(canonical_text.strip())

                # Try native macOS Apple Vision OCR for scanned / handwritten image pages
                if char_count < 25 and image_blocks:
                    ocr_text = ocr_pdf_page(page)
                    if ocr_text and len(ocr_text.strip()) >= 10:
                        canonical_text = ocr_text.strip()
                        normalized_text = normalize_search_text(canonical_text)
                        char_count = len(canonical_text)
                        extracted_blocks = [
                            ExtractedBlock(
                                text=canonical_text,
                                char_start=0,
                                char_end=len(canonical_text),
                                is_heading=False,
                                column_index=0,
                            )
                        ]
                        status = "ocr"
                        warning = "Text extracted via local macOS Apple Vision OCR."
                    elif char_count == 0:
                        status = "empty"
                        warning = (
                            "Image-only or scanned page with no extractable text "
                            "(OCR is not supported in this release)."
                        )
                    else:
                        status = "poor"
                        warning = (
                            "Very little extractable text alongside embedded images; "
                            "content may be scanned or diagram-heavy (OCR is not supported in this release)."
                        )
                elif char_count == 0:
                    status = "empty"
                    warning = "Page contains no extractable text."
                else:
                    status = "ok"
                    warning = None

                pages.append(
                    ExtractedPage(
                        page_index=page_index,
                        page_number=page_number,
                        page_label=page_label,
                        canonical_text=canonical_text,
                        normalized_text=normalized_text,
                        char_count=char_count,
                        extraction_status=status,
                        extraction_warning=warning,
                        blocks=extracted_blocks,
                    )
                )
            except Exception as exc:
                pages.append(
                    ExtractedPage(
                        page_index=page_index,
                        page_number=page_number,
                        page_label=page_label,
                        canonical_text="",
                        normalized_text="",
                        char_count=0,
                        extraction_status="failed",
                        extraction_warning=f"Page extraction failed: {exc}",
                        blocks=[],
                    )
                )

    return pages


def extract_pptx_slides(pptx_path: Path) -> list[ExtractedPage]:
    """Extract PowerPoint (.pptx) slides independently, preserving slide numbers and headings."""
    pages: list[ExtractedPage] = []
    ns = {"a": "http://schemas.openxmlformats.org/drawingml/2006/main"}
    slide_re = re.compile(r"^ppt/slides/slide(\d+)\.xml$")

    with zipfile.ZipFile(pptx_path, "r") as zf:
        slide_entries = []
        for name in zf.namelist():
            m = slide_re.match(name)
            if m:
                slide_entries.append((int(m.group(1)), name))
        slide_entries.sort(key=lambda pair: pair[0])

        for page_index, (slide_num, xml_name) in enumerate(slide_entries):
            root = ET.fromstring(zf.read(xml_name))
            paragraphs: list[str] = []
            for p_el in root.findall(".//a:p", ns):
                texts = [t.text for t in p_el.findall(".//a:t", ns) if t.text]
                line = "".join(texts).strip()
                if line:
                    paragraphs.append(line)

            # Also append speaker notes if present
            notes_name = f"ppt/notesSlides/notesSlide{slide_num}.xml"
            if notes_name in zf.namelist():
                try:
                    n_root = ET.fromstring(zf.read(notes_name))
                    note_lines = []
                    for p_el in n_root.findall(".//a:p", ns):
                        texts = [t.text for t in p_el.findall(".//a:t", ns) if t.text]
                        line = "".join(texts).strip()
                        if line and not line.isdigit():
                            note_lines.append(line)
                    if note_lines:
                        paragraphs.append("Speaker Notes:\n" + "\n".join(note_lines))
                except Exception:
                    pass

            blocks: list[ExtractedBlock] = []
            parts: list[str] = []
            cursor = 0
            for idx, para in enumerate(paragraphs):
                if idx > 0:
                    parts.append("\n\n")
                    cursor += 2
                start = cursor
                parts.append(para)
                cursor += len(para)
                blocks.append(
                    ExtractedBlock(
                        text=para,
                        char_start=start,
                        char_end=cursor,
                        is_heading=(idx == 0 and len(para) <= 120),
                        column_index=0,
                    )
                )

            canonical = "".join(parts)
            pages.append(
                ExtractedPage(
                    page_index=page_index,
                    page_number=page_index + 1,
                    page_label=f"Slide {slide_num}",
                    canonical_text=canonical,
                    normalized_text=normalize_search_text(canonical),
                    char_count=len(canonical.strip()),
                    extraction_status="ok" if canonical.strip() else "empty",
                    extraction_warning=None if canonical.strip() else "Slide contains no extractable text.",
                    blocks=blocks,
                )
            )
    return pages


def extract_markdown_pages(md_path: Path) -> list[ExtractedPage]:
    """Extract Markdown (.md) or plain text (.txt) split by top-level headings into logical sections."""
    raw = md_path.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n").strip()
    if not raw:
        return [
            ExtractedPage(
                page_index=0,
                page_number=1,
                page_label="Section 1",
                canonical_text="",
                normalized_text="",
                char_count=0,
                extraction_status="empty",
                extraction_warning="Document is empty.",
                blocks=[],
            )
        ]

    # Split on # or ## Markdown headings into clean sections
    sections = re.split(r"(?m)^(?=#{1,2}\s+)", raw)
    sections = [s.strip() for s in sections if s.strip()]
    if not sections:
        sections = [raw]

    pages: list[ExtractedPage] = []
    for idx, sec in enumerate(sections):
        lines = sec.splitlines()
        first_line = lines[0].strip() if lines else ""
        is_md_heading = first_line.startswith("#")
        heading_text = first_line.lstrip("#").strip() if is_md_heading else None

        blocks: list[ExtractedBlock] = []
        if is_md_heading and len(lines) > 1:
            body_start = len(lines[0]) + 1
            blocks.append(
                ExtractedBlock(
                    text=heading_text or first_line,
                    char_start=0,
                    char_end=len(lines[0]),
                    is_heading=True,
                    column_index=0,
                )
            )
            body = sec[body_start:].lstrip("\n")
            actual_body_start = sec.find(body, body_start)
            if body:
                blocks.append(
                    ExtractedBlock(
                        text=body,
                        char_start=actual_body_start,
                        char_end=actual_body_start + len(body),
                        is_heading=False,
                        column_index=0,
                    )
                )
        else:
            blocks.append(
                ExtractedBlock(
                    text=sec,
                    char_start=0,
                    char_end=len(sec),
                    is_heading=False,
                    column_index=0,
                )
            )

        pages.append(
            ExtractedPage(
                page_index=idx,
                page_number=idx + 1,
                page_label=(heading_text[:48] if heading_text else f"Section {idx + 1}"),
                canonical_text=sec,
                normalized_text=normalize_search_text(sec),
                char_count=len(sec),
                extraction_status="ok",
                extraction_warning=None,
                blocks=blocks,
            )
        )
    return pages


def extract_document_pages(file_path: Path, source_format: str = "pdf") -> list[ExtractedPage]:
    fmt = source_format.lower().lstrip(".")
    if fmt == "pptx":
        return extract_pptx_slides(file_path)
    if fmt in ("md", "txt"):
        return extract_markdown_pages(file_path)
    return extract_pdf_pages(file_path)

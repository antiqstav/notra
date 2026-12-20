"""Generate zero-fluff Study Guides & Cheat Sheets (PDF) grounded in course notes + professor handouts."""
from datetime import datetime, timezone
import html
from pathlib import Path
import uuid

import fitz  # PyMuPDF
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.exams.math_format import clean_math_notation, math_text_to_pdf_html
from app.ml.ollama_client import OllamaUnavailableError, generate_tutor_text
from app.models import Chunk, Document, IndexGeneration


def collect_course_note_context(
    db: Session,
    user_id: uuid.UUID,
    course_id: uuid.UUID,
    max_chars: int = 14000,
) -> str:
    """Gather representative text from all active course notes, preserving document & page citations."""
    rows = db.execute(
        select(Document.title, Chunk.page_number, Chunk.heading_context, Chunk.canonical_text)
        .join(IndexGeneration, IndexGeneration.document_id == Document.id)
        .join(Chunk, Chunk.generation_id == IndexGeneration.id)
        .where(
            Document.user_id == user_id,
            Document.course_id == course_id,
            Document.deleted_at.is_(None),
            IndexGeneration.status == "active",
        )
        .order_by(Document.created_at.asc(), Chunk.page_index.asc(), Chunk.chunk_index.asc())
    ).all()

    parts: list[str] = []
    total = 0
    for title, page_num, heading, body in rows:
        header = f"[{title}, p. {page_num}]" + (f" {heading}" if heading else "")
        block = f"{header}\n{body.strip()}"
        if total + len(block) > max_chars:
            remaining = max_chars - total
            if remaining > 200:
                parts.append(block[:remaining])
            break
        parts.append(block)
        total += len(block) + 2
    return "\n\n".join(parts)


def build_study_guide_content(
    course_code: str,
    course_name: str,
    exam_name: str,
    guide_format: str,
    course_notes_text: str,
    extra_sheets_text: str,
) -> str:
    """Synthesize a professor-faithful Study Guide or dense Cheat Sheet using local `notra-tutor`."""
    is_cheat = guide_format == "cheat_sheet"
    style_instructions = (
        "Format as a dense, high-yield EXAM CHEAT SHEET: compact bullet points, exact definitions, "
        "formulas, theorems, edge cases, and notation straight from the professor's notes. No prose paragraphs."
        if is_cheat
        else "Format as a structured EXAM STUDY GUIDE organized by topic: key definitions, theorems/rules, "
        "exact formulas/proof outlines, worked patterns, and common traps—using the professor's exact terminology."
    )

    combined_source = ""
    if extra_sheets_text.strip():
        combined_source += f"=== PROFESSOR STUDY SHEETS / EXTRA REVIEW NOTES ===\n{extra_sheets_text[:8000]}\n\n"
    if course_notes_text.strip():
        combined_source += f"=== COURSE LECTURE NOTES ===\n{course_notes_text[:11000]}"

    prompt = (
        f"Course: {course_code} — {course_name}\n"
        f"Exam: {exam_name}\n"
        f"{style_instructions}\n\n"
        "STRICT RULES:\n"
        "- Zero fluff, no intro or outro sentences.\n"
        "- NEVER write raw LaTeX delimiters like \\(, \\), \\[, \\], or $. "
        "Write math cleanly using Unicode symbols, exponents like x^2 or x^(n+1), and fractions like d/dx or (a+b)/c.\n"
        "- Match the professor's exact notation, definitions, and phrasing.\n"
        "- Cite [Document, p. X] next to each topic/definition.\n"
        "- Use '## Topic' headings and '- ' bullets.\n\n"
        f"{combined_source}"
    )

    try:
        raw = generate_tutor_text(prompt, think=False, max_tokens=2200)
        return clean_math_notation(raw)
    except OllamaUnavailableError:
        fallback_lines = [f"## {exam_name} — Extracted Key Notes ({course_code})", ""]
        if extra_sheets_text.strip():
            fallback_lines.append("## Professor Study Sheets")
            fallback_lines.append(extra_sheets_text[:4000])
            fallback_lines.append("")
        if course_notes_text.strip():
            fallback_lines.append("## Course Lecture Notes")
            fallback_lines.append(course_notes_text[:6000])
        return clean_math_notation("\n".join(fallback_lines))


def render_html_to_pdf(
    body_html: str,
    css: str,
    output_path: Path,
    archive: fitz.Archive | None = None,
) -> None:
    """Render styled HTML with Unicode math, superscripts, and SVG stacked fractions across pages."""
    story = fitz.Story(html=body_html, user_css=css, archive=archive)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    writer = fitz.DocumentWriter(str(output_path))
    mediabox = fitz.paper_rect("letter")
    where = mediabox + (46, 46, -46, -46)

    more = 1
    while more:
        dev = writer.begin_page(mediabox)
        more, _ = story.place(where)
        story.draw(dev)
        writer.end_page()
    writer.close()


def _render_cheat_sheet_two_column(
    header_html: str,
    body_html: str,
    output_path: Path,
    archive: fitz.Archive,
) -> int:
    """
    Render a real college exam cheat sheet: dense 2-column layout guaranteed to fit
    on 1 sheet of paper front-and-back (at most 2 PDF pages). Automatically scales
    font size down smoothly if needed so content never spills onto page 3.
    """
    mediabox = fitz.paper_rect("letter")  # 612 x 792 pt
    margin_x = 28.0
    margin_top = 26.0
    margin_bottom = 26.0
    gutter = 16.0
    col_w = (mediabox.width - 2 * margin_x - gutter) / 2.0
    header_h = 34.0

    # Try progressively tighter font sizes until the entire cheat sheet fits in <= 2 pages (front & back)
    font_candidates = [(8.2, 1.48), (7.6, 1.42), (7.0, 1.36), (6.5, 1.30)]

    for idx, (fsize, lh) in enumerate(font_candidates):
        css = f"""
            body {{ font-family: sans-serif; font-size: {fsize}pt; line-height: {lh}; color: #14181f; margin: 0; }}
            h1 {{ font-size: 12.5pt; margin: 0 0 2pt 0; color: #0c1117; line-height: 1.15; }}
            .subtitle {{ font-size: 7.5pt; color: #52606d; margin: 0; line-height: 1.2; }}
            h2 {{ font-size: {fsize + 1.0}pt; color: #0a6e4a; margin: 6pt 0 2pt 0; line-height: 1.25; border-bottom: 0.5pt solid #d8e2dc; padding-bottom: 1pt; }}
            p {{ margin: 0 0 3.5pt 0; }}
            ul {{ margin: 0 0 3.5pt 0; padding-left: 11pt; }}
            li {{ margin: 0 0 2pt 0; }}
            sup {{ font-size: 0.72em; vertical-align: super; line-height: 0; }}
            sub {{ font-size: 0.72em; vertical-align: sub; line-height: 0; }}
        """
        story = fitz.Story(html=body_html, user_css=css, archive=archive)
        header_story = fitz.Story(html=header_html, user_css=css)

        output_path.parent.mkdir(parents=True, exist_ok=True)
        writer = fitz.DocumentWriter(str(output_path))
        pages_used = 0
        more = 1

        while more and pages_used < 2:
            dev = writer.begin_page(mediabox)
            top_y = margin_top
            if pages_used == 0:
                hdr_rect = fitz.Rect(margin_x, margin_top, mediabox.width - margin_x, margin_top + header_h)
                header_story.place(hdr_rect)
                header_story.draw(dev)
                top_y = margin_top + header_h + 4.0

            left_col = fitz.Rect(margin_x, top_y, margin_x + col_w, mediabox.height - margin_bottom)
            right_col = fitz.Rect(
                margin_x + col_w + gutter,
                top_y,
                mediabox.width - margin_x,
                mediabox.height - margin_bottom,
            )

            more, _ = story.place(left_col)
            story.draw(dev)
            if more:
                more, _ = story.place(right_col)
                story.draw(dev)

            writer.end_page()
            pages_used += 1

        writer.close()

        # Fit cleanly within 1 sheet (front + back = <= 2 pages), or accept final tightest pass
        if not more or idx == len(font_candidates) - 1:
            return pages_used

    return 2


def render_study_guide_pdf(
    course_code: str,
    course_name: str,
    exam_name: str,
    guide_format: str,
    content_text: str,
    output_path: Path,
) -> None:
    """Render Study Guide (multi-page) or Cheat Sheet (dense 2-column, max 2 pages front & back)."""
    label = "Cheat Sheet" if guide_format == "cheat_sheet" else "Study Guide"
    today = datetime.now(timezone.utc).strftime("%B %d, %Y")
    is_cheat = guide_format == "cheat_sheet"
    frac_font_pt = 6.8 if is_cheat else 8.4

    archive = fitz.Archive()
    counter = [0]

    header_parts = [
        f"<h1>{html.escape(course_code)} — {html.escape(exam_name)} {label}</h1>",
        f'<div class="subtitle">{html.escape(course_name)} · Generated by Notra ({today})'
        + (" · 1 Sheet (Front &amp; Back)" if is_cheat else "")
        + "</div>",
    ]

    body_parts: list[str] = []
    in_list = False
    for raw_line in content_text.splitlines():
        stripped = raw_line.strip()
        if not stripped:
            if in_list:
                body_parts.append("</ul>")
                in_list = False
            continue

        if stripped.startswith("#"):
            if in_list:
                body_parts.append("</ul>")
                in_list = False
            heading = stripped.lstrip("#").strip()
            body_parts.append(f"<h2>{math_text_to_pdf_html(heading, archive, counter, frac_font_pt)}</h2>")
        elif stripped.startswith(("- ", "* ", "• ")):
            if not in_list:
                body_parts.append("<ul>")
                in_list = True
            body_parts.append(f"<li>{math_text_to_pdf_html(stripped[2:].strip(), archive, counter, frac_font_pt)}</li>")
        else:
            if in_list:
                body_parts.append("</ul>")
                in_list = False
            body_parts.append(f"<p>{math_text_to_pdf_html(stripped, archive, counter, frac_font_pt)}</p>")

    if in_list:
        body_parts.append("</ul>")

    if is_cheat:
        _render_cheat_sheet_two_column("\n".join(header_parts), "\n".join(body_parts), output_path, archive)
        return

    full_html = "\n".join(header_parts + ["<hr />"] + body_parts)
    css = """
        body { font-family: sans-serif; font-size: 10pt; line-height: 1.75; color: #14181f; }
        h1 { font-size: 16pt; margin: 0 0 4pt 0; color: #0c1117; line-height: 1.25; }
        .subtitle { font-size: 9pt; color: #52606d; margin-bottom: 8pt; line-height: 1.3; }
        hr { border: none; border-top: 1px solid #cbd2d9; margin: 6pt 0 12pt 0; }
        h2 { font-size: 11.5pt; color: #0a6e4a; margin: 12pt 0 4pt 0; line-height: 1.35; }
        p { margin: 0 0 6pt 0; }
        ul { margin: 0 0 6pt 0; padding-left: 16pt; }
        li { margin: 0 0 4pt 0; }
        sup { font-size: 0.72em; vertical-align: super; line-height: 0; }
        sub { font-size: 0.72em; vertical-align: sub; line-height: 0; }
    """
    render_html_to_pdf(full_html, css, output_path, archive=archive)

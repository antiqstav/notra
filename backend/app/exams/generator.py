"""
Parse past midterm/final PDFs, select a diverse non-redundant set of questions using
BAAI/bge-small-en-v1.5 embeddings (MMR), attach extracted solutions + grounded course-note
references, and render two clean PDFs:
  1. Mock Exam PDF (questions only, with workspace)
  2. Answer Key PDF (matching numbered solutions & lecture-note citations)
"""
from dataclasses import dataclass
from datetime import datetime, timezone
import html
from pathlib import Path
import re
import uuid

import fitz  # PyMuPDF
import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.exams.math_format import math_text_to_pdf_html
from app.extraction import extract_pdf_pages
from app.ml.models import LocalModelRegistry, ModelUnavailableError, get_model_registry

_Q_SPLIT_RE = re.compile(
    r"(?m)^(?=(?:Problem|Question|Q)\s*\d+[\s.:)\-]|(?:\d{1,2})\.\s+[A-Z(])",
    re.IGNORECASE,
)
_Q_PREFIX_RE = re.compile(
    r"^(?:(?:Problem|Question|Q)\s*\d+[\s.:)\-]+|\d{1,2}\.\s+)",
    re.IGNORECASE,
)
_SOL_SPLIT_RE = re.compile(
    r"(?im)^\s*(?:Solution|Answer|Proof|Key|Rubric)\s*[:.\-]\s*",
)
_POINTS_RE = re.compile(r"\(\s*\d+\s*(?:pts?|points?)\s*\)", re.IGNORECASE)


@dataclass
class ParsedQuestion:
    stem: str
    solution: str | None
    source_filename: str
    source_page: int
    problem_number: int | None = None


_SOLUTION_FILENAME_RE = re.compile(r"(?:sol(?:ution)?s?|key|answers?|rubric)", re.IGNORECASE)
_Q_NUM_RE = re.compile(r"^(?:(?:Problem|Question|Q)\s*(\d+)|(\d{1,2})\.)", re.IGNORECASE)


def is_solution_key_filename(filename: str) -> bool:
    return bool(_SOLUTION_FILENAME_RE.search(filename))


def _normalize_exam_stem(filename: str) -> str:
    base = Path(filename).stem.lower()
    base = _SOLUTION_FILENAME_RE.sub("", base)
    return re.sub(r"[^a-z0-9]+", "", base)


def parse_solutions_from_pdf(pdf_path: Path) -> dict[int, str]:
    """Extract numbered solutions (e.g. Problem 1 -> solution text) from a dedicated solution key PDF."""
    pages = extract_pdf_pages(pdf_path)
    combined = "\n\n".join(p.canonical_text.strip() for p in pages if p.canonical_text.strip())
    if not combined:
        return {}
    solutions: dict[int, str] = {}
    for blk in _Q_SPLIT_RE.split(combined):
        blk = _clean_text(blk)
        if len(blk) < 15:
            continue
        m = _Q_NUM_RE.match(blk)
        if not m:
            continue
        num = int(m.group(1) or m.group(2))
        body = _Q_PREFIX_RE.sub("", blk).strip()
        if body:
            solutions[num] = body[:1400]
    return solutions


def attach_paired_solutions(
    questions: list[ParsedQuestion],
    solution_files: list[tuple[str, dict[int, str]]],
) -> None:
    """Attach solutions from separate solution-key PDFs to matching questions by filename + problem number."""
    if not solution_files:
        return
    for q in questions:
        if q.solution or q.problem_number is None:
            continue
        q_norm = _normalize_exam_stem(q.source_filename)
        # Prefer a solution file whose normalized name overlaps the exam filename
        best_match: str | None = None
        for sol_name, sol_map in solution_files:
            if q.problem_number not in sol_map:
                continue
            s_norm = _normalize_exam_stem(sol_name)
            if s_norm and (s_norm in q_norm or q_norm in s_norm):
                best_match = sol_map[q.problem_number]
                break
        # Fallback if only one solution file was uploaded alongside one exam
        if best_match is None and len(solution_files) == 1:
            best_match = solution_files[0][1].get(q.problem_number)
        if best_match:
            q.solution = best_match


def _clean_text(s: str) -> str:
    s = s.replace("\r\n", "\n")
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def parse_questions_from_pdf(pdf_path: Path, filename: str) -> list[ParsedQuestion]:
    """Extract numbered exam questions (and any inline solutions) from a past exam PDF."""
    pages = extract_pdf_pages(pdf_path)
    full_parts: list[tuple[int, str]] = []
    for p in pages:
        if p.canonical_text.strip():
            full_parts.append((p.page_number, p.canonical_text.strip()))

    if not full_parts:
        return []

    questions: list[ParsedQuestion] = []
    # Combine text while tracking page markers
    combined_chunks: list[tuple[int, str]] = []
    for page_num, txt in full_parts:
        raw_blocks = _Q_SPLIT_RE.split(txt)
        for blk in raw_blocks:
            blk = _clean_text(blk)
            if len(blk) < 35:
                continue
            # Skip exam cover / instruction headers
            low = blk.lower()
            if any(
                hdr in low[:140]
                for hdr in (
                    "do not open",
                    "instructions:",
                    "name:",
                    "student id",
                    "honor code",
                    "total points",
                    "exam rules",
                )
            ) and not re.match(r"^(?:problem|question|q|\d+\.)", low):
                continue
            combined_chunks.append((page_num, blk))

    for page_num, blk in combined_chunks:
        num_match = _Q_NUM_RE.match(blk)
        prob_num = int(num_match.group(1) or num_match.group(2)) if num_match else None

        sol_match = _SOL_SPLIT_RE.search(blk)
        if sol_match:
            raw_stem = blk[: sol_match.start()].strip()
            raw_sol = blk[sol_match.end() :].strip()
        else:
            raw_stem = blk
            raw_sol = None

        stem = _Q_PREFIX_RE.sub("", raw_stem).strip()
        stem = _POINTS_RE.sub("", stem).strip()
        if len(stem) < 25:
            continue

        questions.append(
            ParsedQuestion(
                stem=stem,
                solution=raw_sol if raw_sol and len(raw_sol) >= 5 else None,
                source_filename=filename,
                source_page=page_num,
                problem_number=prob_num,
            )
        )

    # Fallback: if the PDF had unnumbered paragraphs, split by double-newline blocks
    if not questions:
        for page_num, txt in full_parts:
            for para in txt.split("\n\n"):
                para = _clean_text(para)
                if len(para) >= 45:
                    questions.append(
                        ParsedQuestion(
                            stem=para,
                            solution=None,
                            source_filename=filename,
                            source_page=page_num,
                        )
                    )

    return questions


def select_diverse_questions(
    questions: list[ParsedQuestion],
    target_count: int,
    registry: LocalModelRegistry | None = None,
) -> list[ParsedQuestion]:
    """
    Use BAAI/bge-small-en-v1.5 embeddings + MMR diversity selection to deduplicate
    repeated past-exam questions and cover distinct topics across the uploaded exams.
    """
    if len(questions) <= target_count:
        return questions

    reg = registry or get_model_registry()
    try:
        vecs = np.asarray(reg.embed_passages([q.stem for q in questions]), dtype=np.float32)
        centroid = np.mean(vecs, axis=0)
        norm = float(np.linalg.norm(centroid))
        if norm > 0:
            centroid = centroid / norm
        rel_scores = vecs @ centroid

        selected: list[int] = []
        remaining = list(range(len(questions)))
        while remaining and len(selected) < target_count:
            best_i = None
            best_score = -1e9
            for i in remaining:
                rel = float(rel_scores[i])
                if not selected:
                    score = rel
                else:
                    max_sim = max(float(vecs[i] @ vecs[j]) for j in selected)
                    # Heavily penalize near-duplicate repeat questions (>0.88 cosine)
                    if max_sim > 0.88:
                        score = -10.0 - max_sim
                    else:
                        score = 0.45 * rel - 0.55 * max_sim
                if score > best_score:
                    best_score = score
                    best_i = i
            if best_i is None:
                break
            selected.append(best_i)
            remaining.remove(best_i)

        return [questions[i] for i in selected]
    except ModelUnavailableError:
        return questions[:target_count]


def find_note_reference_for_question(
    db: Session,
    user_id: uuid.UUID,
    course_id: uuid.UUID,
    question_stem: str,
    registry: LocalModelRegistry | None = None,
) -> tuple[str, str] | None:
    """
    Find the most relevant passage from the student's uploaded course notes for a question
    using pgvector cosine similarity. Returns (citation_label, excerpt) or None.
    """
    reg = registry or get_model_registry()
    try:
        qvec = reg.embed_query(question_stem[:500])
    except Exception:
        return None

    vec_literal = "[" + ",".join(f"{float(v):.8f}" for v in qvec) + "]"
    row = db.execute(
        text(
            """
            SELECT
                d.title AS document_title,
                c.page_number,
                c.page_label,
                c.canonical_text,
                (1.0 - (c.embedding <=> CAST(:qvec AS vector))) AS similarity
            FROM chunks c
            JOIN index_generations g ON g.id = c.generation_id
            JOIN documents d ON d.id = c.document_id
            WHERE d.user_id = :user_id
              AND d.course_id = :course_id
              AND d.deleted_at IS NULL
              AND g.status = 'active'
              AND c.embedding IS NOT NULL
            ORDER BY (c.embedding <=> CAST(:qvec AS vector)) ASC
            LIMIT 1
            """
        ),
        {"qvec": vec_literal, "user_id": user_id, "course_id": course_id},
    ).mappings().first()

    if row is None or float(row["similarity"]) < 0.42:
        return None

    label_str = (
        f" (label {row['page_label']})"
        if row["page_label"] and str(row["page_label"]) != str(row["page_number"])
        else ""
    )
    citation = f"{row['document_title']} — Page {row['page_number']}{label_str}"
    excerpt = str(row["canonical_text"]).strip()[:420]
    return citation, excerpt


def _write_wrapped_lines(
    doc: fitz.Document,
    page: fitz.Page,
    y: float,
    text_block: str,
    fontsize: float = 10.5,
    fontname: str = "helv",
    color: tuple[float, float, float] = (0.1, 0.1, 0.12),
    left: float = 54.0,
    right: float = 558.0,
    line_height: float = 14.5,
) -> tuple[fitz.Page, float]:
    """Insert multi-line wrapped text, automatically adding new pages when near bottom margin."""
    max_width = right - left
    paragraphs = text_block.split("\n")

    for p_idx, para in enumerate(paragraphs):
        if not para.strip():
            y += line_height * 0.65
            continue

        words = para.split(" ")
        current_line = ""
        for w in words:
            candidate = f"{current_line} {w}".strip() if current_line else w
            w_len = fitz.get_text_length(candidate, fontname=fontname, fontsize=fontsize)
            if w_len <= max_width or not current_line:
                current_line = candidate
            else:
                if y > 730:
                    page = doc.new_page(width=612, height=792)
                    y = 58.0
                page.insert_text((left, y), current_line, fontname=fontname, fontsize=fontsize, color=color)
                y += line_height
                current_line = w

        if current_line:
            if y > 730:
                page = doc.new_page(width=612, height=792)
                y = 58.0
            page.insert_text((left, y), current_line, fontname=fontname, fontsize=fontsize, color=color)
            y += line_height

        if p_idx < len(paragraphs) - 1:
            y += 3.0

    return page, y


def render_mock_exam_pdfs(
    course_code: str,
    course_name: str,
    exam_type: str,
    questions: list[ParsedQuestion],
    note_refs: list[tuple[str, str] | None],
    exam_pdf_path: Path,
    key_pdf_path: Path,
) -> None:
    """Render both the clean Mock Exam PDF and the matching Answer Key PDF with stacked fractions & superscripts."""
    from app.exams.study_guide import render_html_to_pdf

    exam_label = "Final Exam" if exam_type.lower() == "final" else "Midterm Exam"
    today_str = datetime.now(timezone.utc).strftime("%B %d, %Y")

    css = """
        body { font-family: sans-serif; font-size: 10.2pt; line-height: 1.75; color: #14181f; }
        h1 { font-size: 16.5pt; margin: 0 0 4pt 0; color: #0c1117; line-height: 1.25; }
        .subtitle { font-size: 9.2pt; color: #52606d; margin-bottom: 10pt; line-height: 1.3; }
        .name-line { font-size: 10pt; margin-bottom: 8pt; color: #1f2933; }
        hr { border: none; border-top: 1px solid #cbd2d9; margin: 6pt 0 14pt 0; }
        .problem-block { margin-bottom: 18pt; }
        h2 { font-size: 11.5pt; color: #0a6e4a; margin: 12pt 0 5pt 0; line-height: 1.3; }
        .stem { margin: 0 0 8pt 0; }
        .workspace { height: 92pt; border-bottom: 0.75pt solid #e4e7eb; margin-bottom: 10pt; }
        .sol-box { margin: 0 0 6pt 0; }
        .ref-box { font-size: 9.2pt; color: #3e4c59; background: #f5f7fa; padding: 6pt 8pt; border-left: 2pt solid #0a6e4a; margin-bottom: 10pt; }
        sup { font-size: 0.72em; vertical-align: super; line-height: 0; }
        sub { font-size: 0.72em; vertical-align: sub; line-height: 0; }
    """

    def _multiline_html(raw: str, arch: fitz.Archive, cnt: list[int], fpt: float = 8.4) -> str:
        return "<br />".join(math_text_to_pdf_html(ln, arch, cnt, fpt) for ln in raw.splitlines())

    # 1. Mock Exam PDF (Questions only, clean workspace)
    exam_arch = fitz.Archive()
    exam_cnt = [0]
    exam_html = [
        f"<h1>{html.escape(course_code)} — Practice {exam_label}</h1>",
        f'<div class="subtitle">{html.escape(course_name)} · Generated by Notra ({today_str})</div>',
        f'<div class="name-line">Name: ____________________________________ &nbsp;&nbsp;&nbsp; Questions: {len(questions)}</div>',
        "<hr />",
    ]
    for idx, q in enumerate(questions, start=1):
        stem_html = _multiline_html(q.stem, exam_arch, exam_cnt, 8.6)
        exam_html.append(
            f'<div class="problem-block">'
            f"<h2>Problem {idx}</h2>"
            f'<div class="stem">{stem_html}</div>'
            f'<div class="workspace">&nbsp;</div>'
            f"</div>"
        )
    render_html_to_pdf("\n".join(exam_html), css, exam_pdf_path, archive=exam_arch)

    # 2. Answer Key PDF (Matching numbered solutions & course note citations)
    key_arch = fitz.Archive()
    key_cnt = [0]
    key_html = [
        f"<h1>{html.escape(course_code)} — Practice {exam_label} (Answer Key)</h1>",
        f'<div class="subtitle">{html.escape(course_name)} · Solutions &amp; Course Notes References ({today_str})</div>',
        "<hr />",
    ]
    for idx, (q, ref) in enumerate(zip(questions, note_refs), start=1):
        key_html.append(f"<h2>Problem {idx} ({html.escape(q.source_filename)}, p. {q.source_page})</h2>")
        if q.solution:
            sol_html = _multiline_html(q.solution, key_arch, key_cnt, 8.4)
            key_html.append(f'<div class="sol-box"><strong>Solution:</strong><br />{sol_html}</div>')
        if ref is not None:
            citation, excerpt = ref
            ref_html = _multiline_html(excerpt, key_arch, key_cnt, 8.0)
            key_html.append(
                f'<div class="ref-box"><strong>From your notes ({html.escape(citation)}):</strong><br />{ref_html}</div>'
            )
        elif not q.solution:
            key_html.append(
                '<div class="ref-box">No inline solution was in the past exam PDF and no matching course note passage was found.</div>'
            )
    render_html_to_pdf("\n".join(key_html), css, key_pdf_path, archive=key_arch)

"""
Parse past midterm/final PDFs, select a diverse non-redundant set of questions using
BAAI/bge-small-en-v1.5 embeddings (MMR), attach extracted solutions + grounded course-note
references, and render two clean PDFs:
  1. Mock Exam PDF (questions only, with workspace)
  2. Answer Key PDF (matching numbered solutions & lecture-note citations)
"""
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re
import uuid

import fitz  # PyMuPDF
import numpy as np
from sqlalchemy import text
from sqlalchemy.orm import Session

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
    """Render both the clean Mock Exam PDF and the matching Answer Key PDF."""
    exam_label = "Final Exam" if exam_type.lower() == "final" else "Midterm Exam"
    today_str = datetime.now(timezone.utc).strftime("%B %d, %Y")

    # 1. Render Mock Exam PDF (Questions only, clean workspace)
    exam_doc = fitz.open()
    page = exam_doc.new_page(width=612, height=792)
    y = 58.0

    page.insert_text(
        (54, y),
        f"{course_code} — Practice {exam_label}",
        fontname="hebo",
        fontsize=18,
        color=(0.06, 0.08, 0.1),
    )
    y += 22
    page.insert_text(
        (54, y),
        f"{course_name}  ·  Generated by Notra ({today_str})",
        fontname="helv",
        fontsize=10,
        color=(0.35, 0.4, 0.46),
    )
    y += 24
    page.insert_text(
        (54, y),
        f"Name: ____________________________________    Questions: {len(questions)}",
        fontname="helv",
        fontsize=10,
        color=(0.15, 0.18, 0.22),
    )
    y += 12
    page.draw_line((54, y), (558, y), color=(0.75, 0.8, 0.85), width=0.8)
    y += 24

    for idx, q in enumerate(questions, start=1):
        if y > 620:
            page = exam_doc.new_page(width=612, height=792)
            y = 58.0

        page.insert_text(
            (54, y),
            f"Problem {idx}",
            fontname="hebo",
            fontsize=12,
            color=(0.04, 0.45, 0.30),
        )
        y += 16
        page, y = _write_wrapped_lines(exam_doc, page, y, q.stem, fontsize=10.5, line_height=14.5)
        # Generous blank workspace for writing answers
        y += 96
        if y < 720:
            page.draw_line((54, y - 16), (558, y - 16), color=(0.9, 0.92, 0.94), width=0.5)

    exam_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    exam_doc.save(exam_pdf_path)
    exam_doc.close()

    # 2. Render Answer Key PDF (Extracted solutions + grounded course note citations)
    key_doc = fitz.open()
    kpage = key_doc.new_page(width=612, height=792)
    ky = 58.0

    kpage.insert_text(
        (54, ky),
        f"{course_code} — Practice {exam_label} (Answer Key)",
        fontname="hebo",
        fontsize=17,
        color=(0.06, 0.08, 0.1),
    )
    ky += 22
    kpage.insert_text(
        (54, ky),
        f"{course_name}  ·  Solutions & Course Notes References ({today_str})",
        fontname="helv",
        fontsize=10,
        color=(0.35, 0.4, 0.46),
    )
    ky += 14
    kpage.draw_line((54, ky), (558, ky), color=(0.75, 0.8, 0.85), width=0.8)
    ky += 24

    for idx, (q, ref) in enumerate(zip(questions, note_refs), start=1):
        if ky > 650:
            kpage = key_doc.new_page(width=612, height=792)
            ky = 58.0

        kpage.insert_text(
            (54, ky),
            f"Problem {idx}  (Source: {q.source_filename}, p. {q.source_page})",
            fontname="hebo",
            fontsize=11.5,
            color=(0.04, 0.45, 0.30),
        )
        ky += 15

        if q.solution:
            kpage, ky = _write_wrapped_lines(
                key_doc,
                kpage,
                ky,
                f"Solution:\n{q.solution}",
                fontsize=10,
                color=(0.08, 0.1, 0.12),
                line_height=14,
            )
            ky += 6

        if ref is not None:
            citation, excerpt = ref
            kpage, ky = _write_wrapped_lines(
                key_doc,
                kpage,
                ky,
                f"From your notes ({citation}):\n{excerpt}",
                fontsize=9.5,
                color=(0.25, 0.3, 0.36),
                line_height=13.5,
            )
        elif not q.solution:
            kpage, ky = _write_wrapped_lines(
                key_doc,
                kpage,
                ky,
                "No inline solution was included in the uploaded past exam PDF, and no matching course note passage was found. Upload a solution key or lecture notes for this course to enrich future keys.",
                fontsize=9.5,
                color=(0.45, 0.45, 0.5),
                line_height=13.5,
            )

        ky += 18
        if ky < 720:
            kpage.draw_line((54, ky - 8), (558, ky - 8), color=(0.9, 0.92, 0.94), width=0.5)

    key_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    key_doc.save(key_pdf_path)
    key_doc.close()

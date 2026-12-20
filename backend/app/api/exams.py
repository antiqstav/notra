from datetime import datetime, timezone
import json
from pathlib import Path
import re
import tempfile
import uuid

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.config import get_settings
from app.database import get_db
from app.exams.generator import (
    ParsedQuestion,
    attach_paired_solutions,
    find_note_reference_for_question,
    is_solution_key_filename,
    parse_questions_from_pdf,
    parse_solutions_from_pdf,
    render_mock_exam_pdfs,
    select_diverse_questions,
)
from app.exams.study_guide import (
    build_study_guide_content,
    collect_course_note_context,
    render_study_guide_pdf,
)
from app.extraction import extract_pdf_pages
from app.image_utils import convert_image_bytes_to_pdf, is_image_filename
from app.ml.ollama_client import OllamaUnavailableError, generate_tutor_text
from app.models import Course, User

router = APIRouter(prefix="/api/exams", tags=["exams"])


class StudyGuideResponse(BaseModel):
    id: str
    course_id: str
    course_code: str
    course_name: str
    exam_name: str
    guide_format: str
    extra_files: list[str]
    preview_text: str
    created_at: str
    pdf_url: str


class MockExamResponse(BaseModel):
    id: str
    course_id: str
    course_code: str
    course_name: str
    exam_type: str
    exam_number: int = 1
    study_guide_id: str | None = None
    question_count: int
    source_files: list[str]
    created_at: str
    exam_pdf_url: str
    key_pdf_url: str


def _user_guides_dir(user_id: uuid.UUID) -> Path:
    root = get_settings().storage_path / str(user_id) / "study_guides"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _user_exams_dir(user_id: uuid.UUID) -> Path:
    root = get_settings().storage_path / str(user_id) / "mock_exams"
    root.mkdir(parents=True, exist_ok=True)
    return root


# ---------------- Study Guides / Cheat Sheets (Steps 2 & 3) ----------------


@router.get("/study-guides", response_model=list[StudyGuideResponse])
def list_study_guides(
    course_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
):
    base = _user_guides_dir(user.id)
    items: list[StudyGuideResponse] = []
    for meta_file in base.glob("*/meta.json"):
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if course_id is not None and data.get("course_id") != str(course_id):
                continue
            items.append(StudyGuideResponse(**data))
        except Exception:
            continue
    items.sort(key=lambda x: x.created_at, reverse=True)
    return items


@router.post("/study-guide", response_model=StudyGuideResponse, status_code=status.HTTP_201_CREATED)
async def create_study_guide(
    course_id: uuid.UUID = Form(...),
    exam_name: str = Form(default="Final Exam"),
    guide_format: str = Form(default="study_guide"),
    extra_files: list[UploadFile] = File(default=[]),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    course = db.scalar(select(Course).where(Course.id == course_id, Course.user_id == user.id))
    if course is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    fmt = "cheat_sheet" if guide_format.strip().lower() == "cheat_sheet" else "study_guide"
    clean_exam_name = exam_name.strip() or "Final Exam"

    extra_names: list[str] = []
    extra_texts: list[str] = []
    if extra_files:
        with tempfile.TemporaryDirectory() as tmpdir:
            for idx, up in enumerate(extra_files):
                raw = await up.read()
                if not raw:
                    continue
                fname = up.filename or f"extra_{idx + 1}.pdf"
                if is_image_filename(fname):
                    try:
                        raw = convert_image_bytes_to_pdf(raw, fname)
                    except ValueError as exc:
                        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
                elif not raw.lstrip().startswith(b"%PDF"):
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"Extra file '{fname}' must be a PDF or image (.png/.jpg/.webp/.heic).",
                    )
                extra_names.append(fname)
                tmp_path = Path(tmpdir) / f"{idx}_{Path(fname).stem}.pdf"
                tmp_path.write_bytes(raw)
                pages = extract_pdf_pages(tmp_path)
                for p in pages:
                    if p.canonical_text.strip():
                        extra_texts.append(f"[{fname}, p. {p.page_number}]\n{p.canonical_text.strip()}")

    course_notes_text = collect_course_note_context(db, user.id, course.id)
    extra_combined = "\n\n".join(extra_texts)

    if not course_notes_text.strip() and not extra_combined.strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Upload course notes or professor study sheets before generating a study guide.",
        )

    guide_text = build_study_guide_content(
        course_code=course.code,
        course_name=course.name,
        exam_name=clean_exam_name,
        guide_format=fmt,
        course_notes_text=course_notes_text,
        extra_sheets_text=extra_combined,
    )

    guide_id = str(uuid.uuid4())
    guide_dir = _user_guides_dir(user.id) / guide_id
    pdf_path = guide_dir / "study_guide.pdf"
    render_study_guide_pdf(
        course_code=course.code,
        course_name=course.name,
        exam_name=clean_exam_name,
        guide_format=fmt,
        content_text=guide_text,
        output_path=pdf_path,
    )

    (guide_dir / "guide.txt").write_text(guide_text, encoding="utf-8")
    meta = {
        "id": guide_id,
        "course_id": str(course.id),
        "course_code": course.code,
        "course_name": course.name,
        "exam_name": clean_exam_name,
        "guide_format": fmt,
        "extra_files": extra_names,
        "preview_text": guide_text[:1200],
        "created_at": datetime.now(timezone.utc).isoformat(),
        "pdf_url": f"/api/exams/study-guides/{guide_id}/download",
    }
    (guide_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return StudyGuideResponse(**meta)


@router.get("/study-guides/{guide_id}/download")
def download_study_guide(
    guide_id: str,
    user: User = Depends(get_current_user),
):
    guide_dir = (_user_guides_dir(user.id) / guide_id).resolve()
    base = _user_guides_dir(user.id).resolve()
    if not str(guide_dir).startswith(str(base)) or not guide_dir.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Study guide not found.")

    pdf_path = guide_dir / "study_guide.pdf"
    if not pdf_path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file missing.")

    meta = json.loads((guide_dir / "meta.json").read_text(encoding="utf-8"))
    code = meta.get("course_code", "Notra").replace(" ", "_")
    label = "Cheat_Sheet" if meta.get("guide_format") == "cheat_sheet" else "Study_Guide"
    filename = f"{code}_{label}.pdf"
    return FileResponse(
        path=pdf_path,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.delete("/study-guides/{guide_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_study_guide(guide_id: str, user: User = Depends(get_current_user)):
    guide_dir = (_user_guides_dir(user.id) / guide_id).resolve()
    base = _user_guides_dir(user.id).resolve()
    if not str(guide_dir).startswith(str(base)) or not guide_dir.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Study guide not found.")
    for f in guide_dir.iterdir():
        f.unlink(missing_ok=True)
    guide_dir.rmdir()
    return None


# ---------------- Mock Finals / Midterms (Step 4: 2-3 exams, requires >= 2 past exams) ----------------


def _synthesize_mock_exam_with_llm(
    course_code: str,
    exam_label: str,
    exam_num: int,
    question_count: int,
    study_guide_text: str,
    sample_past_questions: list[ParsedQuestion],
) -> list[ParsedQuestion] | None:
    """Use local `notra-tutor` to write fresh practice questions matching the past exams + study guide."""
    past_block = "\n\n".join(
        f"[Past Q{i + 1} from {q.source_filename}]\n{q.stem[:450]}"
        for i, q in enumerate(sample_past_questions[:10])
    )
    guide_snippet = study_guide_text[:4500] if study_guide_text else "(No study guide text provided.)"

    prompt = (
        f"Create Practice {exam_label} #{exam_num} for {course_code} with EXACTLY {question_count} distinct questions.\n"
        "Match the difficulty, notation, and phrasing style of the professor's past exams below, "
        "while covering the topics in the study guide. Write ORIGINAL variations (do not copy verbatim).\n"
        "NEVER use raw LaTeX delimiters like \\(, \\), \\[, \\], $, \\frac, or \\to; use clean Unicode math (x → a, f(x), a/b, x², ≤, ≥, ≠, ∞, ∫, √(x)).\n\n"
        "OUTPUT FORMAT (strictly repeat for every question, zero intro/outro):\n"
        "=== QUESTION 1 ===\n"
        "<Question text>\n"
        "=== SOLUTION 1 ===\n"
        "<Concise step-by-step solution using the professor's notation>\n\n"
        f"STUDY GUIDE:\n{guide_snippet}\n\n"
        f"PAST EXAM STYLE EXAMPLES:\n{past_block}"
    )

    try:
        raw = generate_tutor_text(prompt, think=False, max_tokens=2600, timeout_seconds=240.0)
    except OllamaUnavailableError:
        return None

    pattern = re.compile(
        r"===\s*QUESTION\s*(\d+)\s*===\s*(.*?)\s*===\s*SOLUTION\s*\1\s*===\s*(.*?)(?====\s*QUESTION|\Z)",
        re.DOTALL | re.IGNORECASE,
    )
    parsed: list[ParsedQuestion] = []
    for m in pattern.finditer(raw):
        q_num = int(m.group(1))
        stem = m.group(2).strip()
        sol = m.group(3).strip()
        if len(stem) >= 20:
            parsed.append(
                ParsedQuestion(
                    stem=stem,
                    solution=sol if sol else None,
                    source_filename=f"Notra Mock {exam_label} #{exam_num}",
                    source_page=1,
                    problem_number=q_num,
                )
            )
    return parsed if len(parsed) >= max(2, question_count // 2) else None


@router.get("", response_model=list[MockExamResponse])
def list_mock_exams(
    course_id: uuid.UUID | None = Query(default=None),
    user: User = Depends(get_current_user),
):
    base = _user_exams_dir(user.id)
    items: list[MockExamResponse] = []
    for meta_file in base.glob("*/meta.json"):
        try:
            data = json.loads(meta_file.read_text(encoding="utf-8"))
            if course_id is not None and data.get("course_id") != str(course_id):
                continue
            items.append(MockExamResponse(**data))
        except Exception:
            continue
    items.sort(key=lambda x: x.created_at, reverse=True)
    return items


@router.post("/generate", response_model=list[MockExamResponse], status_code=status.HTTP_201_CREATED)
async def generate_mock_exams(
    course_id: uuid.UUID = Form(...),
    exam_type: str = Form(default="final"),
    num_exams: int = Form(default=1),
    question_count: int = Form(default=8),
    study_guide_id: str | None = Form(default=None),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    course = db.scalar(select(Course).where(Course.id == course_id, Course.user_id == user.id))
    if course is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    # Require at least 2 previous exams to model the professor's exam style
    non_solution_count = sum(1 for f in files if not is_solution_key_filename(f.filename or ""))
    if len(files) < 2 or non_solution_count < 2:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please submit at least 2 previous exam PDFs so Notra can model your professor's exam style.",
        )

    clamped_exams = max(1, min(3, int(num_exams)))
    clamped_q = max(4, min(15, int(question_count)))
    normalized_type = "final" if exam_type.lower().strip() == "final" else "midterm"
    exam_label = "Final" if normalized_type == "final" else "Midterm"

    # Load linked study guide text if provided
    study_guide_text = ""
    if study_guide_id:
        g_txt = _user_guides_dir(user.id) / study_guide_id / "guide.txt"
        if g_txt.is_file():
            study_guide_text = g_txt.read_text(encoding="utf-8")

    all_questions: list[ParsedQuestion] = []
    solution_files: list[tuple[str, dict[int, str]]] = []
    source_names: list[str] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        saved_files: list[tuple[str, Path]] = []
        for idx, up in enumerate(files):
            raw = await up.read()
            fname = up.filename or f"past_exam_{idx + 1}.pdf"
            if is_image_filename(fname):
                try:
                    raw = convert_image_bytes_to_pdf(raw, fname)
                except ValueError as exc:
                    raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
            elif not raw or not raw.lstrip().startswith(b"%PDF"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"File '{fname}' is not a valid PDF or image.",
                )
            source_names.append(fname)
            tmp_path = Path(tmpdir) / f"{idx}_{Path(fname).stem}.pdf"
            tmp_path.write_bytes(raw)
            saved_files.append((fname, tmp_path))

        for fname, tmp_path in saved_files:
            if is_solution_key_filename(fname):
                sol_map = parse_solutions_from_pdf(tmp_path)
                if sol_map:
                    solution_files.append((fname, sol_map))
            else:
                all_questions.extend(parse_questions_from_pdf(tmp_path, fname))

    attach_paired_solutions(all_questions, solution_files)
    if not all_questions:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Could not extract readable exam questions from the uploaded PDFs.",
        )

    created_list: list[MockExamResponse] = []
    remaining_pool = list(all_questions)

    for exam_num in range(1, clamped_exams + 1):
        # Try local `notra-tutor` synthesis first; fall back cleanly to MMR-diverse past questions
        chosen = _synthesize_mock_exam_with_llm(
            course_code=course.code,
            exam_label=exam_label,
            exam_num=exam_num,
            question_count=clamped_q,
            study_guide_text=study_guide_text,
            sample_past_questions=all_questions,
        )
        if not chosen:
            pool = remaining_pool if len(remaining_pool) >= clamped_q else all_questions
            chosen = select_diverse_questions(pool, target_count=clamped_q)
            chosen_stems = {q.stem for q in chosen}
            remaining_pool = [q for q in remaining_pool if q.stem not in chosen_stems]

        note_refs = [
            find_note_reference_for_question(db, user.id, course.id, q.stem)
            for q in chosen
        ]

        exam_id = str(uuid.uuid4())
        exam_dir = _user_exams_dir(user.id) / exam_id
        exam_pdf = exam_dir / "exam.pdf"
        key_pdf = exam_dir / "answer_key.pdf"

        render_mock_exam_pdfs(
            course_code=course.code,
            course_name=course.name if clamped_exams == 1 else f"{course.name} (Mock #{exam_num})",
            exam_type=normalized_type,
            questions=chosen,
            note_refs=note_refs,
            exam_pdf_path=exam_pdf,
            key_pdf_path=key_pdf,
        )

        meta = {
            "id": exam_id,
            "course_id": str(course.id),
            "course_code": course.code,
            "course_name": course.name,
            "exam_type": normalized_type,
            "exam_number": exam_num,
            "study_guide_id": study_guide_id,
            "question_count": len(chosen),
            "source_files": source_names,
            "created_at": datetime.now(timezone.utc).isoformat(),
            "exam_pdf_url": f"/api/exams/{exam_id}/download/exam",
            "key_pdf_url": f"/api/exams/{exam_id}/download/key",
        }
        (exam_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
        created_list.append(MockExamResponse(**meta))

    return created_list


@router.get("/{exam_id}/download/{kind}")
def download_mock_exam_pdf(
    exam_id: str,
    kind: str,
    user: User = Depends(get_current_user),
):
    if kind not in ("exam", "key"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid download kind.")
    exam_dir = (_user_exams_dir(user.id) / exam_id).resolve()
    base = _user_exams_dir(user.id).resolve()
    if not str(exam_dir).startswith(str(base)) or not exam_dir.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mock exam not found.")

    meta_path = exam_dir / "meta.json"
    code = "Notra"
    etype = "Exam"
    num = 1
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        code = meta.get("course_code", "Notra").replace(" ", "_")
        etype = meta.get("exam_type", "exam").capitalize()
        num = meta.get("exam_number", 1)

    pdf_file = exam_dir / ("exam.pdf" if kind == "exam" else "answer_key.pdf")
    if not pdf_file.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file missing.")

    filename = (
        f"{code}_Mock_{etype}_{num}.pdf"
        if kind == "exam"
        else f"{code}_Mock_{etype}_{num}_Answer_Key.pdf"
    )
    return FileResponse(
        path=pdf_file,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.delete("/{exam_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_mock_exam(exam_id: str, user: User = Depends(get_current_user)):
    exam_dir = (_user_exams_dir(user.id) / exam_id).resolve()
    base = _user_exams_dir(user.id).resolve()
    if not str(exam_dir).startswith(str(base)) or not exam_dir.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mock exam not found.")
    for f in exam_dir.iterdir():
        f.unlink(missing_ok=True)
    exam_dir.rmdir()
    return None

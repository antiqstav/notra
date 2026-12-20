from datetime import datetime, timezone
import json
from pathlib import Path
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
    attach_paired_solutions,
    find_note_reference_for_question,
    is_solution_key_filename,
    parse_questions_from_pdf,
    parse_solutions_from_pdf,
    render_mock_exam_pdfs,
    select_diverse_questions,
)
from app.models import Course, User

router = APIRouter(prefix="/api/exams", tags=["exams"])


class MockExamResponse(BaseModel):
    id: str
    course_id: str
    course_code: str
    course_name: str
    exam_type: str
    question_count: int
    source_files: list[str]
    created_at: str
    exam_pdf_url: str
    key_pdf_url: str


def _user_exams_dir(user_id: uuid.UUID) -> Path:
    root = get_settings().storage_path / str(user_id) / "mock_exams"
    root.mkdir(parents=True, exist_ok=True)
    return root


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


@router.post("/generate", response_model=MockExamResponse, status_code=status.HTTP_201_CREATED)
async def generate_mock_exam(
    course_id: uuid.UUID = Form(...),
    exam_type: str = Form(default="final"),
    question_count: int = Form(default=8),
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    course = db.scalar(select(Course).where(Course.id == course_id, Course.user_id == user.id))
    if course is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    if not files:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload at least one past exam PDF.")

    clamped_count = max(3, min(20, int(question_count)))
    normalized_type = "final" if exam_type.lower().strip() == "final" else "midterm"

    all_questions = []
    solution_files: list[tuple[str, dict[int, str]]] = []
    source_names: list[str] = []

    with tempfile.TemporaryDirectory() as tmpdir:
        saved_files: list[tuple[str, Path]] = []
        for idx, up in enumerate(files):
            raw = await up.read()
            fname = up.filename or f"past_exam_{idx + 1}.pdf"
            if not raw or not raw.lstrip().startswith(b"%PDF"):
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail=f"File '{fname}' is not a valid PDF.",
                )
            source_names.append(fname)
            tmp_path = Path(tmpdir) / f"{idx}_{Path(fname).name}"
            tmp_path.write_bytes(raw)
            saved_files.append((fname, tmp_path))

        has_non_solution = any(not is_solution_key_filename(fn) for fn, _ in saved_files)
        for fname, tmp_path in saved_files:
            if has_non_solution and is_solution_key_filename(fname):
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

    selected = select_diverse_questions(all_questions, target_count=clamped_count)
    note_refs = [
        find_note_reference_for_question(db, user.id, course.id, q.stem)
        for q in selected
    ]

    exam_id = str(uuid.uuid4())
    exam_dir = _user_exams_dir(user.id) / exam_id
    exam_pdf = exam_dir / "exam.pdf"
    key_pdf = exam_dir / "answer_key.pdf"

    render_mock_exam_pdfs(
        course_code=course.code,
        course_name=course.name,
        exam_type=normalized_type,
        questions=selected,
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
        "question_count": len(selected),
        "source_files": source_names,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "exam_pdf_url": f"/api/exams/{exam_id}/download/exam",
        "key_pdf_url": f"/api/exams/{exam_id}/download/key",
    }
    (exam_dir / "meta.json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return MockExamResponse(**meta)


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
    etype = "exam"
    if meta_path.is_file():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        code = meta.get("course_code", "Notra").replace(" ", "_")
        etype = meta.get("exam_type", "exam").capitalize()

    pdf_file = exam_dir / ("exam.pdf" if kind == "exam" else "answer_key.pdf")
    if not pdf_file.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="PDF file missing.")

    filename = f"{code}_Mock_{etype}.pdf" if kind == "exam" else f"{code}_Mock_{etype}_Answer_Key.pdf"
    return FileResponse(
        path=pdf_file,
        media_type="application/pdf",
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.delete("/{exam_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_mock_exam(
    exam_id: str,
    user: User = Depends(get_current_user),
):
    exam_dir = (_user_exams_dir(user.id) / exam_id).resolve()
    base = _user_exams_dir(user.id).resolve()
    if not str(exam_dir).startswith(str(base)) or not exam_dir.is_dir():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Mock exam not found.")
    for f in exam_dir.iterdir():
        f.unlink(missing_ok=True)
    exam_dir.rmdir()
    return None

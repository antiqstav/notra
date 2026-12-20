import base64
import json
import re
import uuid

import fitz
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.exams.math_format import clean_math_notation
from app.ml.math_verify import verify_question_math
from app.ml.models import ModelUnavailableError, QueryTooLongError
from app.ml.ollama_client import (
    OllamaUnavailableError,
    generate_tutor_text,
    get_active_ollama_model,
    is_vision_model,
    stream_tutor_chat,
)
from app.models import Document, DocumentVersion, Page, User
from app.schemas import (
    FollowupSourceRef,
    SearchRequest,
    SearchResponse,
    SearchResultItem,
    TutorFollowupRequest,
    TutorSearchRequest,
    TutorSearchResponse,
)
from app.search.pipeline import execute_search
from app.storage import PrivatePDFStorage

router = APIRouter(prefix="/api/search", tags=["search"])

_MAX_CHARS_PER_PAGE = 3200
_MAX_CONTINUATION_CHARS = 950
_MAX_TOTAL_CONTEXT_CHARS = 9500


def _clean_page_text_for_llm(raw: str) -> str:
    """Repair common PDF slide extraction breaks (like `d\\ndx`) before feeding pages to the LLM."""
    s = raw.replace("\r\n", "\n").replace("\r", "\n")
    s = re.sub(r"(?m)^([d∂Δ][A-Za-z]?)\s*\n\s*([d∂Δ][A-Za-z])\b", r"\1/\2", s)
    s = re.sub(r"[ \t]{2,}", " ", s)
    s = re.sub(r"\n{3,}", "\n\n", s)
    return s.strip()


def _build_full_page_context(
    db: Session,
    user_id: uuid.UUID,
    sources: list[SearchResultItem] | list[FollowupSourceRef],
) -> str:
    """
    Fetch the FULL canonical text of the matched lecture note pages (plus next-page
    continuation for the top hit if a theorem/example spans two pages), rather than
    short UI search snippets.
    """
    if not sources:
        return "(No matching lecture note passages found.)"

    owned_doc_ids = set(
        db.scalars(
            select(Document.id).where(
                Document.id.in_([s.document_id for s in sources]),
                Document.user_id == user_id,
                Document.deleted_at.is_(None),
            )
        ).all()
    )
    if not owned_doc_ids:
        return "(No matching lecture note passages found.)"

    owned_sources = [s for s in sources if s.document_id in owned_doc_ids]
    if not owned_sources:
        return "(No matching lecture note passages found.)"

    # Batch-fetch all matched pages (+ next-page continuation for top hit) in one query
    gen_ids = list({s.generation_id for s in owned_sources})
    wanted_indices = {s.page_index for s in owned_sources}
    wanted_indices.add(owned_sources[0].page_index + 1)
    page_rows = db.scalars(
        select(Page).where(
            Page.generation_id.in_(gen_ids),
            Page.page_index.in_(list(wanted_indices)),
        )
    ).all()
    page_map: dict[tuple[uuid.UUID, int], Page] = {
        (p.generation_id, p.page_index): p for p in page_rows
    }

    seen_pages: set[tuple[uuid.UUID, int]] = set()
    blocks: list[str] = []
    total_chars = 0

    for idx, src in enumerate(owned_sources):
        key = (src.generation_id, src.page_index)
        if key in seen_pages:
            continue
        seen_pages.add(key)

        page_row = page_map.get(key)
        full_text = _clean_page_text_for_llm(page_row.canonical_text if page_row else "")
        if not full_text and isinstance(src, SearchResultItem):
            full_text = _clean_page_text_for_llm(src.excerpt)
        if not full_text:
            continue

        remaining = _MAX_TOTAL_CONTEXT_CHARS - total_chars
        if remaining <= 200:
            break
        snippet = full_text[: min(_MAX_CHARS_PER_PAGE, remaining)]
        heading = getattr(src, "heading_context", None)
        hdr = f"[{src.document_title}, p. {src.page_number}]"
        if heading:
            hdr += f" — {heading}"
        blocks.append(f"{hdr}\n{snippet}")
        total_chars += len(snippet)

        # Include next-page continuation for the #1 matched page so proofs/worked examples aren't cut in half
        if idx == 0 and total_chars + 300 < _MAX_TOTAL_CONTEXT_CHARS:
            next_key = (src.generation_id, src.page_index + 1)
            if next_key not in seen_pages:
                next_page = page_map.get(next_key)
                if next_page and next_page.canonical_text.strip():
                    seen_pages.add(next_key)
                    cont_text = _clean_page_text_for_llm(next_page.canonical_text)[:_MAX_CONTINUATION_CHARS]
                    blocks.append(f"[{src.document_title}, p. {src.page_number + 1} (continuation)]\n{cont_text}")
                    total_chars += len(cont_text)

    return "\n\n".join(blocks) if blocks else "(No matching lecture note passages found.)"


def _render_vision_images(
    db: Session,
    user_id: uuid.UUID,
    sources: list[SearchResultItem] | list[FollowupSourceRef],
    max_images: int = 1,
) -> list[str]:
    """
    When a vision-capable local model (e.g., gemma3:4b) is active, render the top
    matched PDF page as a compact base64 PNG so the model can see diagrams, graphs,
    and handwritten math directly.
    """
    if not sources:
        return []
    storage = PrivatePDFStorage()
    encoded: list[str] = []

    for src in sources[:max_images]:
        doc = db.scalar(
            select(Document).where(
                Document.id == src.document_id,
                Document.user_id == user_id,
                Document.deleted_at.is_(None),
            )
        )
        if doc is None:
            continue
        ver = db.scalar(
            select(DocumentVersion).where(
                DocumentVersion.id == src.document_version_id,
                DocumentVersion.document_id == doc.id,
            )
        )
        if ver is None or ver.source_format != "pdf":
            continue
        try:
            pdf_path = storage.get_absolute_path(ver.storage_path)
            with fitz.open(pdf_path) as pdf:
                if 0 <= src.page_index < len(pdf):
                    page = pdf[src.page_index]
                    # Keep resolution crisp yet fast on 8 GB Apple Silicon (~125 DPI, max ~1200px)
                    rect = page.rect
                    scale = min(125.0 / 72.0, 1200.0 / max(rect.width, rect.height, 1.0))
                    pix = page.get_pixmap(matrix=fitz.Matrix(scale, scale), alpha=False)
                    png_bytes = pix.tobytes("png")
                    encoded.append(base64.b64encode(png_bytes).decode("ascii"))
        except Exception:
            continue

    return encoded


def _build_tutor_prompt(
    question: str,
    notes_context: str,
    student_attempt: str,
    verified_note: str | None,
    has_images: bool,
) -> str:
    sections = [f"LECTURE NOTES (FULL MATCHED PAGES):\n{notes_context}"]
    if has_images:
        sections.append(
            "ATTACHED PAGE IMAGE: The rendered PDF page image of the top matched lecture note is attached. "
            "Inspect any diagrams, graphs, circuits, plots, or handwritten equations visible on it."
        )
    if verified_note:
        sections.append(
            f"VERIFIED SYMBOLIC COMPUTATION (SymPy ground truth — do not contradict this result):\n{verified_note}"
        )
    sections.append(f"QUESTION:\n{question}")

    if student_attempt:
        sections.append(f"STUDENT'S ATTEMPTED ANSWER:\n{student_attempt}")
        sections.append(
            "Respond with EXACTLY these two non-empty sections, writing all equations inline on the same line "
            "(never split d/dx across lines and never leave blank spaces for formulas):\n"
            "ANSWER:\n"
            "<Write the complete step-by-step solution and final result using the professor's notation, citing [Document, p. X] only if directly relevant.>\n\n"
            "YOUR ANSWER:\n"
            "<Start with Correct, Partially Correct, or Incorrect, then briefly explain why the student's work succeeds or where it breaks.>"
        )
    else:
        sections.append(
            "Answer directly with zero fluff. Write all equations cleanly inline (e.g., d/dx (x^3) = 3x^2 — never split "
            "fractions across lines or leave blank gaps for formulas). Match the professor's exact notation and cite [Document, p. X] where relevant."
        )
    return "\n\n".join(sections)


def _split_answer_and_feedback(raw_out: str, has_student_attempt: bool) -> tuple[str, str | None]:
    answer_text = raw_out.strip()
    feedback_text: str | None = None
    if has_student_attempt:
        m = re.search(r"ANSWER:\s*(.*?)\s*YOUR ANSWER:\s*(.*)", raw_out, re.DOTALL | re.IGNORECASE)
        if m:
            answer_text = m.group(1).strip()
            feedback_text = m.group(2).strip()
    return (
        clean_math_notation(answer_text),
        clean_math_notation(feedback_text) if feedback_text else None,
    )


@router.post("", response_model=SearchResponse)
def search_notes(
    payload: SearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    try:
        return execute_search(db=db, user_id=user.id, req=payload)
    except QueryTooLongError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except ModelUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))


@router.post("/tutor", response_model=TutorSearchResponse)
def tutor_search(
    payload: TutorSearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Non-streaming Tutor endpoint (full-page context + SymPy + Vision)."""
    try:
        search_res = execute_search(
            db=db,
            user_id=user.id,
            req=SearchRequest(
                query=payload.question,
                mode="smart",
                course_ids=payload.course_ids,
                limit=payload.limit,
            ),
        )
    except QueryTooLongError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except ModelUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))

    active_model = get_active_ollama_model()
    notes_context = _build_full_page_context(db, user.id, search_res.results)
    student_attempt = (payload.student_answer or "").strip()
    math_ver = verify_question_math(payload.question, student_attempt or None)
    images = _render_vision_images(db, user.id, search_res.results) if is_vision_model(active_model) else []

    prompt = _build_tutor_prompt(
        question=payload.question,
        notes_context=notes_context,
        student_attempt=student_attempt,
        verified_note=math_ver.prompt_note if math_ver else None,
        has_images=bool(images),
    )

    try:
        raw_out = generate_tutor_text(
            prompt,
            max_tokens=1400,
            images=images or None,
            model_override=active_model,
        )
    except OllamaUnavailableError as exc:
        return TutorSearchResponse(
            question=payload.question,
            results=search_res.results,
            answer=None,
            student_answer_feedback=None,
            model_used=None,
            vision_used=False,
            verified_math=math_ver.computed_display if math_ver else None,
            tutor_warning=str(exc),
        )

    answer_clean, feedback_clean = _split_answer_and_feedback(raw_out, bool(student_attempt))
    return TutorSearchResponse(
        question=payload.question,
        results=search_res.results,
        answer=answer_clean,
        student_answer_feedback=feedback_clean,
        model_used=active_model,
        vision_used=bool(images),
        verified_math=math_ver.computed_display if math_ver else None,
        tutor_warning=None,
    )


@router.post("/tutor/stream")
def tutor_search_stream(
    payload: TutorSearchRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Live NDJSON streaming Tutor endpoint:
    1. Immediately yields matched note sources + SymPy verification metadata.
    2. Streams tokens from local Ollama using full-page notes context (+ PDF page image if Vision model active).
    3. Yields final formatted answer & student-answer feedback.
    """
    try:
        search_res = execute_search(
            db=db,
            user_id=user.id,
            req=SearchRequest(
                query=payload.question,
                mode="smart",
                course_ids=payload.course_ids,
                limit=payload.limit,
            ),
        )
    except QueryTooLongError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))
    except ModelUnavailableError as exc:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(exc))

    active_model = get_active_ollama_model()
    notes_context = _build_full_page_context(db, user.id, search_res.results)
    student_attempt = (payload.student_answer or "").strip()
    math_ver = verify_question_math(payload.question, student_attempt or None)
    images = _render_vision_images(db, user.id, search_res.results) if is_vision_model(active_model) else []

    prompt = _build_tutor_prompt(
        question=payload.question,
        notes_context=notes_context,
        student_attempt=student_attempt,
        verified_note=math_ver.prompt_note if math_ver else None,
        has_images=bool(images),
    )

    serialized_results = [r.model_dump(mode="json") for r in search_res.results]
    verified_display = math_ver.computed_display if math_ver else None
    vision_used = bool(images)

    user_message: dict = {"role": "user", "content": prompt}
    if images:
        user_message["images"] = images

    def event_stream():
        meta = {
            "type": "meta",
            "question": payload.question,
            "results": serialized_results,
            "model_used": active_model,
            "vision_used": vision_used,
            "verified_math": verified_display,
        }
        yield json.dumps(meta) + "\n"

        accumulated: list[str] = []
        try:
            for token in stream_tutor_chat(
                messages=[user_message],
                max_tokens=1400,
                model_override=active_model,
            ):
                accumulated.append(token)
                yield json.dumps({"type": "token", "text": token}) + "\n"
        except OllamaUnavailableError as exc:
            yield json.dumps({"type": "warning", "message": str(exc)}) + "\n"
            return

        full_raw = "".join(accumulated)
        answer_clean, feedback_clean = _split_answer_and_feedback(full_raw, bool(student_attempt))
        yield json.dumps(
            {
                "type": "done",
                "answer": answer_clean,
                "student_answer_feedback": feedback_clean,
                "model_used": active_model,
                "vision_used": vision_used,
                "verified_math": verified_display,
            }
        ) + "\n"

    return StreamingResponse(
        event_stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/tutor/followup/stream")
def tutor_followup_stream(
    payload: TutorFollowupRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Live streaming follow-up thread grounded in the same matched full-page lecture notes
    and prior conversation turns.
    """
    active_model = get_active_ollama_model()
    notes_context = _build_full_page_context(db, user.id, payload.sources)
    math_ver = verify_question_math(payload.followup_question, None)
    images = _render_vision_images(db, user.id, payload.sources) if is_vision_model(active_model) else []

    context_preamble = f"LECTURE NOTES (FULL MATCHED PAGES):\n{notes_context}"
    if images:
        context_preamble += (
            "\n\nATTACHED PAGE IMAGE: The rendered PDF page of the top matched note is attached."
        )

    messages: list[dict] = []
    if payload.history:
        for i, turn in enumerate(payload.history):
            content = turn.content
            if i == 0 and turn.role == "user":
                content = f"{context_preamble}\n\nQUESTION:\n{content}"
            msg: dict = {"role": turn.role, "content": content}
            if i == 0 and turn.role == "user" and images:
                msg["images"] = images
            messages.append(msg)
        followup_body = payload.followup_question
        if math_ver:
            followup_body = (
                f"VERIFIED SYMBOLIC COMPUTATION (SymPy ground truth):\n{math_ver.prompt_note}\n\n"
                f"FOLLOW-UP QUESTION:\n{payload.followup_question}"
            )
        followup_body += (
            "\n\nAnswer this follow-up directly with zero fluff, staying consistent with the lecture notes "
            "and prior steps above. Write every formula inline cleanly (e.g., d/dx (3x^2) = 6x) — never output raw LaTeX delimiters or leave blank gaps for equations."
        )
        messages.append({"role": "user", "content": followup_body})
    else:
        prompt = _build_tutor_prompt(
            question=payload.followup_question,
            notes_context=notes_context,
            student_attempt="",
            verified_note=math_ver.prompt_note if math_ver else None,
            has_images=bool(images),
        )
        msg = {"role": "user", "content": prompt}
        if images:
            msg["images"] = images
        messages.append(msg)

    verified_display = math_ver.computed_display if math_ver else None
    vision_used = bool(images)

    def event_stream():
        yield json.dumps(
            {
                "type": "meta",
                "model_used": active_model,
                "vision_used": vision_used,
                "verified_math": verified_display,
            }
        ) + "\n"

        accumulated: list[str] = []
        try:
            for token in stream_tutor_chat(
                messages=messages,
                max_tokens=1100,
                model_override=active_model,
            ):
                accumulated.append(token)
                yield json.dumps({"type": "token", "text": token}) + "\n"
        except OllamaUnavailableError as exc:
            yield json.dumps({"type": "warning", "message": str(exc)}) + "\n"
            return

        clean_ans = clean_math_notation("".join(accumulated).strip())
        yield json.dumps(
            {
                "type": "done",
                "answer": clean_ans,
                "model_used": active_model,
                "vision_used": vision_used,
                "verified_math": verified_display,
            }
        ) + "\n"

    return StreamingResponse(
        event_stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

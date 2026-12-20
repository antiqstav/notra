import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.models import Bookmark, Document, DocumentVersion, User
from app.schemas import BookmarkCreate, BookmarkResponse

router = APIRouter(prefix="/api/bookmarks", tags=["bookmarks"])


def _auto_prompt(heading: str | None, doc_title: str, page_number: int) -> str:
    if heading and heading.strip():
        clean = heading.strip()
        return f"Explain: {clean}"
    return f"Key concept from {doc_title} (p. {page_number})"


@router.get("", response_model=list[BookmarkResponse])
def list_bookmarks(
    course_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = (
        select(Bookmark, Document.title, DocumentVersion.source_format)
        .join(Document, Document.id == Bookmark.document_id)
        .join(DocumentVersion, DocumentVersion.id == Bookmark.document_version_id)
        .where(Bookmark.user_id == user.id, Document.deleted_at.is_(None))
    )
    if course_id is not None:
        stmt = stmt.where(Bookmark.course_id == course_id)
    stmt = stmt.order_by(Bookmark.created_at.desc())

    rows = db.execute(stmt).all()
    return [
        BookmarkResponse(
            id=bm.id,
            course_id=bm.course_id,
            document_id=bm.document_id,
            document_version_id=bm.document_version_id,
            document_title=title,
            source_format=src_fmt,
            page_index=bm.page_index,
            page_number=bm.page_number,
            page_label=bm.page_label,
            heading_context=bm.heading_context,
            excerpt=bm.excerpt,
            prompt_question=bm.prompt_question or _auto_prompt(bm.heading_context, title, bm.page_number),
            created_at=bm.created_at,
        )
        for bm, title, src_fmt in rows
    ]


@router.post("", response_model=BookmarkResponse, status_code=status.HTTP_201_CREATED)
def create_bookmark(
    payload: BookmarkCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    doc = db.scalar(
        select(Document).where(
            Document.id == payload.document_id,
            Document.user_id == user.id,
            Document.deleted_at.is_(None),
        )
    )
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")

    ver = db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.id == payload.document_version_id,
            DocumentVersion.document_id == doc.id,
        )
    )
    if ver is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document version not found.")

    existing = db.scalar(
        select(Bookmark).where(
            Bookmark.user_id == user.id,
            Bookmark.document_version_id == ver.id,
            Bookmark.page_index == payload.page_index,
        )
    )
    if existing is not None:
        existing.excerpt = payload.excerpt
        if payload.heading_context:
            existing.heading_context = payload.heading_context
        if payload.prompt_question:
            existing.prompt_question = payload.prompt_question
        db.commit()
        db.refresh(existing)
        bm = existing
    else:
        bm = Bookmark(
            user_id=user.id,
            course_id=doc.course_id,
            document_id=doc.id,
            document_version_id=ver.id,
            page_index=payload.page_index,
            page_number=payload.page_number,
            page_label=payload.page_label,
            heading_context=payload.heading_context,
            excerpt=payload.excerpt,
            prompt_question=payload.prompt_question
            or _auto_prompt(payload.heading_context, doc.title, payload.page_number),
        )
        db.add(bm)
        db.commit()
        db.refresh(bm)

    return BookmarkResponse(
        id=bm.id,
        course_id=bm.course_id,
        document_id=bm.document_id,
        document_version_id=bm.document_version_id,
        document_title=doc.title,
        source_format=ver.source_format,
        page_index=bm.page_index,
        page_number=bm.page_number,
        page_label=bm.page_label,
        heading_context=bm.heading_context,
        excerpt=bm.excerpt,
        prompt_question=bm.prompt_question,
        created_at=bm.created_at,
    )


@router.delete("/{bookmark_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_bookmark(
    bookmark_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    bm = db.scalar(select(Bookmark).where(Bookmark.id == bookmark_id, Bookmark.user_id == user.id))
    if bm is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Bookmark not found.")
    db.delete(bm)
    db.commit()
    return None

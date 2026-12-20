from datetime import datetime, timezone
import io
from pathlib import Path
import uuid
import zipfile

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
import numpy as np
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.auth import get_current_user
from app.database import get_db
from app.image_utils import convert_image_bytes_to_pdf, is_image_filename
from app.models import Chunk, Course, Document, DocumentVersion, IndexGeneration, Job, Page, User
from app.schemas import (
    DocumentDetailResponse,
    DocumentRenameRequest,
    DocumentResponse,
    DocumentUploadResponse,
    ExtractedPageContentResponse,
    GenerationStatusResponse,
    PageWarningResponse,
    RelatedPageResponse,
)
from app.search.cache import get_query_cache
from app.search.topics import get_or_compute_generation_topics
from app.storage import PrivatePDFStorage
from app.worker.jobs import enqueue_index_job

router = APIRouter(prefix="/api/documents", tags=["documents"])


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _serialize_document(db: Session, doc: Document) -> DocumentResponse:
    latest_ver = db.scalar(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.version_number.desc())
        .limit(1)
    )
    latest_gen = db.scalar(
        select(IndexGeneration)
        .where(IndexGeneration.document_id == doc.id)
        .order_by(IndexGeneration.created_at.desc())
        .limit(1)
    )
    active_gen = (
        db.get(IndexGeneration, doc.active_generation_id)
        if doc.active_generation_id is not None
        else None
    )
    topics = get_or_compute_generation_topics(db, active_gen)
    return DocumentResponse(
        id=doc.id,
        course_id=doc.course_id,
        title=doc.title,
        active_version_id=doc.active_version_id,
        active_generation_id=doc.active_generation_id,
        source_format=latest_ver.source_format if latest_ver else "pdf",
        latest_version_number=latest_ver.version_number if latest_ver else 1,
        latest_generation=GenerationStatusResponse.model_validate(latest_gen) if latest_gen else None,
        active_generation=GenerationStatusResponse.model_validate(active_gen) if active_gen else None,
        topics=topics,
        created_at=doc.created_at,
        updated_at=doc.updated_at,
    )


def _get_owned_document(db: Session, user: User, document_id: uuid.UUID) -> Document:
    doc = db.scalar(
        select(Document).where(
            Document.id == document_id,
            Document.user_id == user.id,
            Document.deleted_at.is_(None),
        )
    )
    if doc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found.")
    return doc


@router.get("", response_model=list[DocumentResponse])
def list_documents(
    course_id: uuid.UUID | None = Query(default=None),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    stmt = select(Document).where(Document.user_id == user.id, Document.deleted_at.is_(None))
    if course_id is not None:
        stmt = stmt.where(Document.course_id == course_id)
    stmt = stmt.order_by(Document.updated_at.desc())
    docs = db.scalars(stmt).all()
    return [_serialize_document(db, d) for d in docs]


@router.get("/{document_id}", response_model=DocumentDetailResponse)
def get_document_detail(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    doc = _get_owned_document(db, user, document_id)
    resp = _serialize_document(db, doc)

    warnings: list[PageWarningResponse] = []
    target_gen_id = doc.active_generation_id or (resp.latest_generation.id if resp.latest_generation else None)
    if target_gen_id is not None:
        bad_pages = db.scalars(
            select(Page)
            .where(Page.generation_id == target_gen_id, Page.extraction_status != "ok")
            .order_by(Page.page_index.asc())
        ).all()
        warnings = [
            PageWarningResponse(
                page_index=p.page_index,
                page_number=p.page_number,
                page_label=p.page_label,
                extraction_status=p.extraction_status,
                extraction_warning=p.extraction_warning,
            )
            for p in bad_pages
        ]
    return DocumentDetailResponse(document=resp, page_warnings=warnings)


def _detect_format(filename: str) -> str:
    ext = filename.rsplit(".", 1)[-1].lower() if "." in filename else "pdf"
    if ext in ("pdf", "pptx", "md", "txt"):
        return ext
    return "pdf"


@router.post("", response_model=DocumentUploadResponse, status_code=status.HTTP_201_CREATED)
async def upload_document(
    course_id: uuid.UUID = Form(...),
    title: str | None = Form(default=None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    course = db.scalar(select(Course).where(Course.id == course_id, Course.user_id == user.id))
    if course is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    content = await file.read()
    filename = file.filename or "document.pdf"
    doc_title = (title or Path(filename).stem).strip() or "Untitled Notes"

    if is_image_filename(filename):
        try:
            content = convert_image_bytes_to_pdf(content, filename)
            filename = f"{Path(filename).stem}.pdf"
        except ValueError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    source_format = _detect_format(filename)

    doc = Document(user_id=user.id, course_id=course.id, title=doc_title)
    db.add(doc)
    db.flush()

    version_id = uuid.uuid4()
    storage = PrivatePDFStorage()
    try:
        rel_path, sha256, byte_size = storage.save_file(
            user.id, doc.id, version_id, content, source_format=source_format
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    ver = DocumentVersion(
        id=version_id,
        document_id=doc.id,
        version_number=1,
        original_filename=filename,
        source_format=source_format,
        storage_path=rel_path,
        sha256=sha256,
        byte_size=byte_size,
    )
    db.add(ver)
    db.flush()

    gen = IndexGeneration(
        document_id=doc.id,
        document_version_id=ver.id,
        generation_number=1,
        status="pending",
    )
    db.add(gen)
    db.flush()

    job = enqueue_index_job(db, doc.id, gen.id)
    try:
        db.commit()
    except Exception:
        db.rollback()
        storage.delete_file(rel_path)
        raise

    return DocumentUploadResponse(
        document=_serialize_document(db, doc),
        job_id=job.id,
        generation_id=gen.id,
    )


@router.post("/upload-zip", status_code=status.HTTP_201_CREATED)
async def upload_zip_bundle(
    course_id: uuid.UUID = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Unpack a .zip archive and ingest every PDF inside as a separate indexed note.
    Automatically ignores macOS __MACOSX metadata folders, hidden files, and non-PDFs.
    """
    course = db.scalar(select(Course).where(Course.id == course_id, Course.user_id == user.id))
    if course is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Course not found.")

    raw_zip = await file.read()
    if not raw_zip or not zipfile.is_zipfile(io.BytesIO(raw_zip)):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Uploaded file is not a valid .zip archive.")

    storage = PrivatePDFStorage()
    uploaded: list[dict] = []
    skipped: list[str] = []
    saved_paths: list[str] = []

    try:
        with zipfile.ZipFile(io.BytesIO(raw_zip), "r") as zf:
            members = [m for m in zf.infolist() if not m.is_dir()]
            if len(members) > 150:
                raise HTTPException(
                    status_code=status.HTTP_400_BAD_REQUEST,
                    detail="Zip archive contains too many files (maximum 150).",
                )

            for info in members:
                name = info.filename
                parts = Path(name).parts
                is_pdf = name.lower().endswith(".pdf")
                is_img = is_image_filename(name)
                if (
                    "__MACOSX" in parts
                    or any(p.startswith(".") for p in parts)
                    or (not is_pdf and not is_img)
                ):
                    skipped.append(name)
                    continue

                if info.file_size > 100 * 1024 * 1024:
                    skipped.append(f"{name} (over 100 MB)")
                    continue

                content = zf.read(info)
                base_filename = Path(name).name
                doc_title = Path(base_filename).stem.strip() or "Untitled Notes"

                if is_img:
                    try:
                        content = convert_image_bytes_to_pdf(content, base_filename)
                        base_filename = f"{doc_title}.pdf"
                    except ValueError:
                        skipped.append(name)
                        continue
                elif not content.lstrip().startswith(b"%PDF"):
                    skipped.append(name)
                    continue

                doc = Document(user_id=user.id, course_id=course.id, title=doc_title)
                db.add(doc)
                db.flush()

                version_id = uuid.uuid4()
                rel_path, sha256, byte_size = storage.save_file(
                    user.id, doc.id, version_id, content, source_format="pdf"
                )
                saved_paths.append(rel_path)

                ver = DocumentVersion(
                    id=version_id,
                    document_id=doc.id,
                    version_number=1,
                    original_filename=base_filename,
                    source_format="pdf",
                    storage_path=rel_path,
                    sha256=sha256,
                    byte_size=byte_size,
                )
                db.add(ver)
                db.flush()

                gen = IndexGeneration(
                    document_id=doc.id,
                    document_version_id=ver.id,
                    generation_number=1,
                    status="pending",
                )
                db.add(gen)
                db.flush()

                job = enqueue_index_job(db, doc.id, gen.id)
                uploaded.append({"title": doc_title, "document_id": str(doc.id), "job_id": str(job.id)})

        if not uploaded:
            db.rollback()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No valid PDF or image files were found inside the uploaded .zip archive.",
            )

        db.commit()
    except HTTPException:
        db.rollback()
        for p in saved_paths:
            storage.delete_file(p)
        raise
    except Exception as exc:
        db.rollback()
        for p in saved_paths:
            storage.delete_file(p)
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Failed to unpack zip: {exc}")

    return {"uploaded_count": len(uploaded), "uploaded": uploaded, "skipped": skipped}


@router.post("/{document_id}/replace", response_model=DocumentUploadResponse)
async def replace_document(
    document_id: uuid.UUID,
    title: str | None = Form(default=None),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Create a new immutable DocumentVersion and IndexGeneration.
    The previous active generation remains searchable until the new generation publishes atomically.
    """
    doc = _get_owned_document(db, user, document_id)
    content = await file.read()
    filename = file.filename or "document.pdf"
    source_format = _detect_format(filename)

    max_ver = db.scalar(
        select(func.coalesce(func.max(DocumentVersion.version_number), 0)).where(
            DocumentVersion.document_id == doc.id
        )
    )
    next_ver_num = int(max_ver or 0) + 1
    version_id = uuid.uuid4()

    storage = PrivatePDFStorage()
    try:
        rel_path, sha256, byte_size = storage.save_file(
            user.id, doc.id, version_id, content, source_format=source_format
        )
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc))

    if title and title.strip():
        doc.title = title.strip()
    doc.updated_at = _utcnow()

    ver = DocumentVersion(
        id=version_id,
        document_id=doc.id,
        version_number=next_ver_num,
        original_filename=filename,
        source_format=source_format,
        storage_path=rel_path,
        sha256=sha256,
        byte_size=byte_size,
    )
    db.add(ver)
    db.flush()

    gen = IndexGeneration(
        document_id=doc.id,
        document_version_id=ver.id,
        generation_number=1,
        status="pending",
    )
    db.add(gen)
    db.flush()

    job = enqueue_index_job(db, doc.id, gen.id)
    try:
        db.commit()
    except Exception:
        db.rollback()
        storage.delete_file(rel_path)
        raise

    return DocumentUploadResponse(
        document=_serialize_document(db, doc),
        job_id=job.id,
        generation_id=gen.id,
    )


@router.post("/{document_id}/retry", response_model=DocumentUploadResponse)
def retry_document_indexing(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Retry indexing on the latest version by creating a fresh generation and job."""
    doc = _get_owned_document(db, user, document_id)
    latest_ver = db.scalar(
        select(DocumentVersion)
        .where(DocumentVersion.document_id == doc.id)
        .order_by(DocumentVersion.version_number.desc())
        .limit(1)
    )
    if latest_ver is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No document version to retry.")

    max_gen = db.scalar(
        select(func.coalesce(func.max(IndexGeneration.generation_number), 0)).where(
            IndexGeneration.document_version_id == latest_ver.id
        )
    )
    gen = IndexGeneration(
        document_id=doc.id,
        document_version_id=latest_ver.id,
        generation_number=int(max_gen or 0) + 1,
        status="pending",
    )
    db.add(gen)
    db.flush()

    job = enqueue_index_job(db, doc.id, gen.id)
    db.commit()

    return DocumentUploadResponse(
        document=_serialize_document(db, doc),
        job_id=job.id,
        generation_id=gen.id,
    )


@router.patch("/{document_id}", response_model=DocumentResponse)
def rename_document(
    document_id: uuid.UUID,
    payload: DocumentRenameRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    doc = _get_owned_document(db, user, document_id)
    cleaned = payload.title.strip()
    if not cleaned:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Title cannot be empty.")
    doc.title = cleaned
    doc.updated_at = _utcnow()
    db.commit()
    get_query_cache().invalidate_user(user.id)
    return _serialize_document(db, doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Exclude document immediately from search, file access, and cached results,
    cancel pending jobs, and enqueue private storage cleanup.
    """
    doc = _get_owned_document(db, user, document_id)
    now = _utcnow()
    doc.deleted_at = now
    doc.active_generation_id = None
    doc.active_version_id = None
    doc.updated_at = now

    # Mark active/pending generations as deleted
    gens = db.scalars(select(IndexGeneration).where(IndexGeneration.document_id == doc.id)).all()
    for g in gens:
        if g.status in ("active", "pending", "extracting", "chunking", "embedding"):
            g.status = "deleted"

    # Cancel queued jobs
    queued_jobs = db.scalars(
        select(Job).where(Job.document_id == doc.id, Job.status == "queued")
    ).all()
    for j in queued_jobs:
        j.status = "cancelled"
        j.completed_at = now

    # Enqueue cleanup job for private PDF artifacts
    cleanup_job = Job(
        job_type="cleanup_document",
        document_id=doc.id,
        generation_id=None,
        status="queued",
        stage="queued",
        attempts=0,
        max_attempts=3,
    )
    db.add(cleanup_job)
    db.commit()

    get_query_cache().invalidate_user(user.id)
    return None


@router.get("/{document_id}/versions/{version_id}/file")
def get_document_pdf(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    download: bool = Query(default=False),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """
    Authorized access to a specific immutable PDF version.
    Enforces user ownership and excludes deleted documents immediately.
    """
    doc = _get_owned_document(db, user, document_id)
    ver = db.scalar(
        select(DocumentVersion).where(
            DocumentVersion.id == version_id,
            DocumentVersion.document_id == doc.id,
        )
    )
    if ver is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document version not found.")

    storage = PrivatePDFStorage()
    try:
        abs_path = storage.get_absolute_path(ver.storage_path)
    except FileNotFoundError:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Stored PDF file is missing on disk.",
        )

    disposition = "attachment" if download else "inline"
    safe_name = ver.original_filename.replace('"', "")
    media_types = {
        "pdf": "application/pdf",
        "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "md": "text/markdown; charset=utf-8",
        "txt": "text/plain; charset=utf-8",
    }
    return FileResponse(
        path=abs_path,
        media_type=media_types.get(ver.source_format, "application/octet-stream"),
        headers={
            "Cache-Control": "private, no-store",
            "Content-Disposition": f'{disposition}; filename="{safe_name}"',
        },
    )


@router.get("/{document_id}/versions/{version_id}/pages", response_model=list[ExtractedPageContentResponse])
def list_version_pages(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Return extracted page/slide text for rendering PPTX slides and Markdown notes."""
    doc = _get_owned_document(db, user, document_id)
    gen = db.scalar(
        select(IndexGeneration)
        .where(
            IndexGeneration.document_id == doc.id,
            IndexGeneration.document_version_id == version_id,
            IndexGeneration.status == "active",
        )
        .order_by(IndexGeneration.created_at.desc())
        .limit(1)
    )
    if gen is None:
        return []

    pages = db.scalars(
        select(Page).where(Page.generation_id == gen.id).order_by(Page.page_index.asc())
    ).all()
    return [
        ExtractedPageContentResponse(
            page_index=p.page_index,
            page_number=p.page_number,
            page_label=p.page_label,
            canonical_text=p.canonical_text,
            extraction_status=p.extraction_status,
        )
        for p in pages
    ]


@router.get(
    "/{document_id}/versions/{version_id}/pages/{page_index}/related",
    response_model=list[RelatedPageResponse],
)
def get_related_pages(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    page_index: int,
    limit: int = Query(default=3, ge=1, le=6),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Find semantically related pages across other notes/lectures using pgvector embeddings."""
    doc = _get_owned_document(db, user, document_id)
    page_chunks = db.scalars(
        select(Chunk)
        .join(IndexGeneration, IndexGeneration.id == Chunk.generation_id)
        .where(
            Chunk.document_id == doc.id,
            Chunk.document_version_id == version_id,
            Chunk.page_index == page_index,
            IndexGeneration.status == "active",
            Chunk.embedding.is_not(None),
        )
    ).all()
    if not page_chunks:
        return []

    vecs = [np.asarray(c.embedding, dtype=np.float32) for c in page_chunks if c.embedding is not None]
    if not vecs:
        return []
    centroid = np.mean(np.stack(vecs, axis=0), axis=0)
    norm = float(np.linalg.norm(centroid))
    if norm <= 0:
        return []
    centroid = centroid / norm
    vec_literal = "[" + ",".join(f"{float(v):.8f}" for v in centroid) + "]"

    rows = db.execute(
        text(
            """
            SELECT
                c.document_id,
                c.document_version_id,
                d.title AS document_title,
                d.course_id,
                dv.source_format,
                c.page_index,
                c.page_number,
                c.page_label,
                c.heading_context,
                c.canonical_text,
                (1.0 - (c.embedding <=> CAST(:qvec AS vector))) AS similarity
            FROM chunks c
            JOIN index_generations g ON g.id = c.generation_id
            JOIN documents d ON d.id = c.document_id
            JOIN document_versions dv ON dv.id = c.document_version_id
            WHERE d.user_id = :user_id
              AND d.deleted_at IS NULL
              AND g.status = 'active'
              AND c.embedding IS NOT NULL
              AND NOT (c.document_version_id = :ver_id AND c.page_index = :page_idx)
            ORDER BY (c.embedding <=> CAST(:qvec AS vector)) ASC, c.id ASC
            LIMIT 24
            """
        ),
        {
            "qvec": vec_literal,
            "user_id": user.id,
            "ver_id": version_id,
            "page_idx": page_index,
        },
    ).mappings().all()

    seen_pages: set[tuple[uuid.UUID, int]] = set()
    results: list[RelatedPageResponse] = []
    for r in rows:
        key = (r["document_version_id"], r["page_index"])
        if key in seen_pages:
            continue
        seen_pages.add(key)
        sim = float(r["similarity"])
        if sim < 0.38:
            continue
        results.append(
            RelatedPageResponse(
                document_id=r["document_id"],
                document_version_id=r["document_version_id"],
                document_title=r["document_title"],
                course_id=r["course_id"],
                source_format=r["source_format"],
                page_index=r["page_index"],
                page_number=r["page_number"],
                page_label=r["page_label"],
                heading_context=r["heading_context"],
                excerpt=r["canonical_text"][:260],
                similarity=round(sim, 4),
            )
        )
        if len(results) >= limit:
            break
    return results

from datetime import datetime, timedelta, timezone
import logging
import os
import socket
import uuid

from sqlalchemy import delete, select, text
from sqlalchemy.orm import Session

from app.chunking import chunk_page
from app.config import get_settings
from app.database import SessionLocal
from app.extraction import extract_document_pages
from app.ml.models import LocalModelRegistry, ModelUnavailableError, get_model_registry
from app.models import Chunk, Document, DocumentVersion, IndexGeneration, Job, Page
from app.search.cache import get_query_cache
from app.search.topics import compute_semantic_topics
from app.storage import PrivatePDFStorage

logger = logging.getLogger("notra.worker")


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def default_worker_id() -> str:
    return f"{socket.gethostname()}-{os.getpid()}"


def enqueue_index_job(db: Session, document_id: uuid.UUID, generation_id: uuid.UUID) -> Job:
    settings = get_settings()
    job = Job(
        job_type="index_generation",
        document_id=document_id,
        generation_id=generation_id,
        status="queued",
        stage="queued",
        attempts=0,
        max_attempts=settings.job_max_attempts,
    )
    db.add(job)
    return job


def claim_next_job(db: Session, worker_id: str) -> Job | None:
    """
    Claim the next eligible queued job or expired-lease running job using
    FOR UPDATE SKIP LOCKED. Commits immediately so heavy work runs outside the lock.
    """
    settings = get_settings()
    now = utcnow()
    lease_until = now + timedelta(seconds=settings.job_lease_seconds)

    row = db.execute(
        text(
            """
            SELECT id
            FROM jobs
            WHERE (
                status = 'queued'
                OR (status = 'running' AND lease_expires_at IS NOT NULL AND lease_expires_at < :now)
            )
              AND attempts < max_attempts
            ORDER BY created_at ASC
            FOR UPDATE SKIP LOCKED
            LIMIT 1
            """
        ),
        {"now": now},
    ).first()

    if row is None:
        return None

    job = db.get(Job, row[0])
    if job is None:
        return None

    job.status = "running"
    job.attempts += 1
    job.worker_id = worker_id
    job.lease_expires_at = lease_until
    job.updated_at = now
    db.commit()
    db.refresh(job)
    return job


def _renew_lease(db: Session, job_id: uuid.UUID, worker_id: str, stage: str) -> bool:
    settings = get_settings()
    now = utcnow()
    job = db.get(Job, job_id)
    if job is None or job.worker_id != worker_id or job.status != "running":
        return False
    job.stage = stage
    job.lease_expires_at = now + timedelta(seconds=settings.job_lease_seconds)
    job.updated_at = now
    db.commit()
    return True


def _is_generation_still_valid(db: Session, document_id: uuid.UUID, generation_id: uuid.UUID) -> bool:
    doc = db.get(Document, document_id)
    gen = db.get(IndexGeneration, generation_id)
    if doc is None or gen is None:
        return False
    if doc.deleted_at is not None:
        return False
    if gen.status in ("superseded", "deleted"):
        return False
    return True


def _build_embedding_input(heading_context: str | None, canonical_text: str) -> str:
    if heading_context:
        return f"{heading_context}\n{canonical_text}"
    return canonical_text


def _populate_chunk_tsvectors(db: Session, generation_id: uuid.UUID, document_title: str) -> None:
    """
    Populate weighted PostgreSQL tsvectors:
      - Weight A: document title
      - Weight B: heading context
      - Weight C: normalized chunk body
    Uses both 'english' (prose) and 'simple' (technical terms/identifiers) configs.
    """
    db.execute(
        text(
            """
            UPDATE chunks
            SET
                tsv_english =
                    setweight(to_tsvector('english', coalesce(:title, '')), 'A') ||
                    setweight(to_tsvector('english', coalesce(heading_context, '')), 'B') ||
                    setweight(to_tsvector('english', coalesce(normalized_text, '')), 'C'),
                tsv_simple =
                    setweight(to_tsvector('simple', coalesce(:title, '')), 'A') ||
                    setweight(to_tsvector('simple', coalesce(heading_context, '')), 'B') ||
                    setweight(to_tsvector('simple', coalesce(normalized_text, '')), 'C')
            WHERE generation_id = :gen_id
            """
        ),
        {"title": document_title, "gen_id": generation_id},
    )


def process_index_generation_job(
    job_id: uuid.UUID,
    worker_id: str,
    storage: PrivatePDFStorage | None = None,
    registry: LocalModelRegistry | None = None,
    skip_embeddings: bool = False,
) -> bool:
    """
    Execute an index_generation job end-to-end with:
      - Long extraction/chunking/embedding outside DB claim transactions
      - Idempotent page/chunk writes on retry
      - Stale-worker guard before atomic publish
    Returns True if completed/published, False if failed or aborted.
    """
    settings = get_settings()
    store = storage or PrivatePDFStorage()
    reg = registry or get_model_registry()

    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None or job.generation_id is None:
            return False
        generation_id = job.generation_id
        document_id = job.document_id

        if not _is_generation_still_valid(db, document_id, generation_id):
            job.status = "cancelled"
            job.stage = "completed"
            job.completed_at = utcnow()
            db.commit()
            return False

        gen = db.get(IndexGeneration, generation_id)
        doc = db.get(Document, document_id)
        ver = db.get(DocumentVersion, gen.document_version_id)
        if gen is None or doc is None or ver is None:
            return False

        doc_title = doc.title
        doc_user_id = doc.user_id
        storage_rel_path = ver.storage_path
        source_format = ver.source_format
        version_id = ver.id

        gen.status = "extracting"
        gen.error_message = None
        gen.config_snapshot = reg.index_config_snapshot()
        db.commit()
        _renew_lease(db, job_id, worker_id, "extracting")

    try:
        # 1. Extract pages/slides outside DB transaction
        file_path = store.get_absolute_path(storage_rel_path)
        extracted_pages = extract_document_pages(file_path, source_format=source_format)

        with SessionLocal() as db:
            if not _is_generation_still_valid(db, document_id, generation_id):
                _cancel_stale_job(db, job_id, generation_id)
                return False

            # Idempotent cleanup in case this is a retry after a crash
            db.execute(delete(Chunk).where(Chunk.generation_id == generation_id))
            db.execute(delete(Page).where(Page.generation_id == generation_id))

            ver = db.get(DocumentVersion, version_id)
            if ver is not None:
                ver.page_count = len(extracted_pages)

            page_rows: dict[int, uuid.UUID] = {}
            poor_count = 0
            for ep in extracted_pages:
                if ep.extraction_status in ("empty", "poor", "failed"):
                    poor_count += 1
                p = Page(
                    generation_id=generation_id,
                    document_version_id=version_id,
                    page_index=ep.page_index,
                    page_number=ep.page_number,
                    page_label=ep.page_label,
                    canonical_text=ep.canonical_text,
                    normalized_text=ep.normalized_text,
                    char_count=ep.char_count,
                    extraction_status=ep.extraction_status,
                    extraction_warning=ep.extraction_warning,
                )
                db.add(p)
                db.flush()
                page_rows[ep.page_index] = p.id

            gen = db.get(IndexGeneration, generation_id)
            gen.total_pages = len(extracted_pages)
            gen.processed_pages = len(extracted_pages)
            gen.poor_extraction_pages = poor_count
            gen.status = "chunking"
            db.commit()
            _renew_lease(db, job_id, worker_id, "chunking")

        # 2. Chunk pages outside DB transaction using embedding tokenizer
        tokenizer = reg.get_embedding_tokenizer()
        chunk_records: list[tuple[uuid.UUID, object]] = []  # (page_id, PageChunk)
        for ep in extracted_pages:
            page_chunks = chunk_page(
                ep,
                tokenizer=tokenizer,
                target_tokens=settings.chunk_target_tokens,
                overlap_tokens=settings.chunk_overlap_tokens,
                model_max_tokens=settings.embedding_max_tokens,
            )
            for pc in page_chunks:
                chunk_records.append((page_rows[ep.page_index], pc))

        chunk_ids: list[uuid.UUID] = []
        embed_inputs: list[str] = []

        with SessionLocal() as db:
            if not _is_generation_still_valid(db, document_id, generation_id):
                _cancel_stale_job(db, job_id, generation_id)
                return False

            for page_id, pc in chunk_records:
                c = Chunk(
                    generation_id=generation_id,
                    document_id=document_id,
                    document_version_id=version_id,
                    page_id=page_id,
                    page_index=pc.page_index,
                    page_number=pc.page_number,
                    page_label=pc.page_label,
                    chunk_index=pc.chunk_index,
                    heading_context=pc.heading_context,
                    canonical_text=pc.canonical_text,
                    normalized_text=pc.normalized_text,
                    char_start=pc.char_start,
                    char_end=pc.char_end,
                    token_count=pc.token_count,
                )
                db.add(c)
                db.flush()
                chunk_ids.append(c.id)
                embed_inputs.append(_build_embedding_input(pc.heading_context, pc.canonical_text))

            _populate_chunk_tsvectors(db, generation_id, doc_title)

            gen = db.get(IndexGeneration, generation_id)
            gen.total_chunks = len(chunk_ids)
            gen.processed_chunks = 0
            gen.status = "embedding" if not skip_embeddings else "publishing"
            db.commit()
            _renew_lease(db, job_id, worker_id, "embedding")

        # 3. Batch embed chunks outside DB transaction
        if not skip_embeddings and embed_inputs:
            batch_size = settings.embedding_batch_size
            for start in range(0, len(embed_inputs), batch_size):
                batch_texts = embed_inputs[start : start + batch_size]
                batch_ids = chunk_ids[start : start + batch_size]
                vectors = reg.embed_passages(batch_texts)

                with SessionLocal() as db:
                    if not _is_generation_still_valid(db, document_id, generation_id):
                        _cancel_stale_job(db, job_id, generation_id)
                        return False

                    for cid, vec in zip(batch_ids, vectors):
                        chunk_obj = db.get(Chunk, cid)
                        if chunk_obj is not None:
                            chunk_obj.embedding = vec

                    gen = db.get(IndexGeneration, generation_id)
                    gen.processed_chunks = min(len(embed_inputs), start + len(batch_ids))
                    gen.config_snapshot = reg.index_config_snapshot()
                    db.commit()
                    _renew_lease(db, job_id, worker_id, "embedding")

        # 4. Atomic publish with stale-worker guard
        with SessionLocal() as db:
            doc = db.execute(
                select(Document).where(Document.id == document_id).with_for_update()
            ).scalar_one_or_none()
            gen = db.get(IndexGeneration, generation_id)
            job = db.get(Job, job_id)

            if doc is None or gen is None or job is None:
                return False

            if doc.deleted_at is not None:
                gen.status = "deleted"
                job.status = "cancelled"
                job.stage = "completed"
                job.completed_at = utcnow()
                db.commit()
                return False

            # Guard: do not let an older generation supersede a newer active one
            if doc.active_generation_id is not None:
                current_active = db.get(IndexGeneration, doc.active_generation_id)
                if current_active is not None and current_active.created_at > gen.created_at:
                    gen.status = "superseded"
                    gen.superseded_at = utcnow()
                    job.status = "cancelled"
                    job.stage = "completed"
                    job.completed_at = utcnow()
                    db.commit()
                    return False
                if current_active is not None and current_active.id != gen.id:
                    current_active.status = "superseded"
                    current_active.superseded_at = utcnow()
                    db.flush()

            now = utcnow()
            topics = compute_semantic_topics(db, gen.id, registry=reg)
            snap = dict(gen.config_snapshot or {})
            snap["topics"] = topics
            gen.config_snapshot = snap
            gen.status = "active"
            gen.activated_at = now
            gen.processed_chunks = gen.total_chunks
            doc.active_version_id = gen.document_version_id
            doc.active_generation_id = gen.id
            doc.updated_at = now

            job.status = "completed"
            job.stage = "completed"
            job.completed_at = now
            job.lease_expires_at = None
            job.updated_at = now
            db.commit()

        get_query_cache().invalidate_user(doc_user_id)
        return True

    except Exception as exc:
        logger.exception("Indexing job %s failed: %s", job_id, exc)
        with SessionLocal() as db:
            job = db.get(Job, job_id)
            gen = db.get(IndexGeneration, generation_id)
            now = utcnow()
            if job is not None:
                job.last_error = str(exc)
                job.updated_at = now
                job.lease_expires_at = None
                if job.attempts >= job.max_attempts or isinstance(exc, (FileNotFoundError, ValueError)):
                    job.status = "failed"
                    job.stage = "failed"
                    if gen is not None and gen.status not in ("active", "superseded", "deleted"):
                        gen.status = "failed"
                        gen.error_message = str(exc)
                else:
                    # Requeue for bounded retry
                    job.status = "queued"
                    job.stage = "queued"
            db.commit()
        return False


def _cancel_stale_job(db: Session, job_id: uuid.UUID, generation_id: uuid.UUID) -> None:
    job = db.get(Job, job_id)
    gen = db.get(IndexGeneration, generation_id)
    now = utcnow()
    if gen is not None and gen.status not in ("active", "superseded"):
        gen.status = "deleted"
    if job is not None:
        job.status = "cancelled"
        job.stage = "completed"
        job.completed_at = now
        job.lease_expires_at = None
    db.commit()


def run_one_job(
    worker_id: str | None = None,
    storage: PrivatePDFStorage | None = None,
    registry: LocalModelRegistry | None = None,
    skip_embeddings: bool = False,
) -> bool:
    """Claim and process a single job if available. Returns True if a job was claimed."""
    wid = worker_id or default_worker_id()
    with SessionLocal() as db:
        job = claim_next_job(db, wid)
        if job is None:
            return False
        job_id = job.id
        job_type = job.job_type

    if job_type == "index_generation":
        process_index_generation_job(
            job_id=job_id,
            worker_id=wid,
            storage=storage,
            registry=registry,
            skip_embeddings=skip_embeddings,
        )
        return True

    if job_type == "cleanup_document":
        _process_cleanup_job(job_id, storage or PrivatePDFStorage())
        return True

    return False


def _process_cleanup_job(job_id: uuid.UUID, storage: PrivatePDFStorage) -> None:
    with SessionLocal() as db:
        job = db.get(Job, job_id)
        if job is None:
            return
        versions = db.scalars(
            select(DocumentVersion).where(DocumentVersion.document_id == job.document_id)
        ).all()
        for v in versions:
            storage.delete_file(v.storage_path)
        job.status = "completed"
        job.stage = "completed"
        job.completed_at = utcnow()
        job.lease_expires_at = None
        db.commit()

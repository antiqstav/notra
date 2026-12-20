import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.search.fusion import ChunkCandidate


def run_semantic_search(
    db: Session,
    user_id: uuid.UUID,
    query_vector: list[float],
    course_ids: list[uuid.UUID] | None = None,
    document_ids: list[uuid.UUID] | None = None,
) -> list[ChunkCandidate]:
    """
    Exact pgvector cosine distance search over eligible active chunks.
    Applies user, course, document, deletion, and active-generation filters in SQL.
    """
    settings = get_settings()
    limit = settings.semantic_max_candidates

    where_clauses = [
        "d.user_id = :user_id",
        "d.deleted_at IS NULL",
        "g.status = 'active'",
        "c.embedding IS NOT NULL",
    ]
    vec_literal = "[" + ",".join(f"{v:.8f}" for v in query_vector) + "]"
    params: dict = {
        "user_id": user_id,
        "qvec": vec_literal,
        "limit": limit,
    }
    if course_ids:
        where_clauses.append("d.course_id = ANY(:course_ids)")
        params["course_ids"] = course_ids
    if document_ids:
        where_clauses.append("d.id = ANY(:document_ids)")
        params["document_ids"] = document_ids

    sql = text(
        f"""
        SELECT
            c.id AS chunk_id,
            c.document_id,
            c.document_version_id,
            c.generation_id,
            d.course_id,
            d.title AS document_title,
            c.page_index,
            c.page_number,
            c.page_label,
            c.heading_context,
            c.canonical_text,
            c.normalized_text,
            c.char_start,
            c.char_end,
            (c.embedding <=> CAST(:qvec AS vector)) AS cosine_distance
        FROM chunks c
        JOIN index_generations g ON g.id = c.generation_id
        JOIN documents d ON d.id = c.document_id
        WHERE {" AND ".join(where_clauses)}
        ORDER BY cosine_distance ASC, c.id ASC
        LIMIT :limit
        """
    )

    rows = db.execute(sql, params).mappings().all()
    return [
        ChunkCandidate(
            chunk_id=r["chunk_id"],
            document_id=r["document_id"],
            document_version_id=r["document_version_id"],
            generation_id=r["generation_id"],
            course_id=r["course_id"],
            document_title=r["document_title"],
            page_index=r["page_index"],
            page_number=r["page_number"],
            page_label=r["page_label"],
            heading_context=r["heading_context"],
            canonical_text=r["canonical_text"],
            normalized_text=r["normalized_text"],
            char_start=r["char_start"],
            char_end=r["char_end"],
            semantic_rank=idx,
            semantic_distance=float(r["cosine_distance"]),
        )
        for idx, r in enumerate(rows, start=1)
    ]

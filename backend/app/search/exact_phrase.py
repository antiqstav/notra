import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.extraction import normalize_search_text
from app.search.fusion import ChunkCandidate


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def run_exact_phrase_search(
    db: Session,
    user_id: uuid.UUID,
    query: str,
    case_sensitive: bool = False,
    course_ids: list[uuid.UUID] | None = None,
    document_ids: list[uuid.UUID] | None = None,
    max_candidates: int = 50,
) -> list[ChunkCandidate]:
    """
    Authorized literal phrase search.
    - Never uses stemming or embeddings.
    - Preserves punctuation (e.g., O(log n), x == 0 vs x = 0).
    - Default (case_sensitive=False): normalizes case and whitespace consistently.
    - Literal (case_sensitive=True): matches exact characters in canonical_text.
    """
    # Strip optional outer quotes if user wrapped the phrase in quotes
    cleaned = query.strip()
    if len(cleaned) >= 2 and cleaned[0] == '"' and cleaned[-1] == '"':
        cleaned = cleaned[1:-1]

    if not cleaned:
        return []

    if case_sensitive:
        target_expr = "c.canonical_text"
        heading_expr = "coalesce(c.heading_context, '')"
        needle = cleaned
    else:
        target_expr = "c.normalized_text"
        heading_expr = "lower(regexp_replace(coalesce(c.heading_context, ''), '\\s+', ' ', 'g'))"
        needle = normalize_search_text(cleaned)

    if not needle:
        return []

    where_clauses = [
        "d.user_id = :user_id",
        "d.deleted_at IS NULL",
        "g.status = 'active'",
        f"({target_expr} LIKE :pattern ESCAPE '\\' OR {heading_expr} LIKE :pattern ESCAPE '\\')",
    ]
    params: dict = {
        "user_id": user_id,
        "pattern": f"%{_escape_like(needle)}%",
        "needle": needle,
        "limit": max_candidates,
    }
    if course_ids:
        where_clauses.append("d.course_id = ANY(:course_ids)")
        params["course_ids"] = course_ids
    if document_ids:
        where_clauses.append("d.id = ANY(:document_ids)")
        params["document_ids"] = document_ids

    # Order matches: heading matches first, then earlier match position in body, then title/page/id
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
            CASE
                WHEN {heading_expr} LIKE :pattern ESCAPE '\\' THEN 0
                ELSE strpos({target_expr}, :needle)
            END AS match_pos
        FROM chunks c
        JOIN index_generations g ON g.id = c.generation_id
        JOIN documents d ON d.id = c.document_id
        WHERE {" AND ".join(where_clauses)}
        ORDER BY match_pos ASC, d.title ASC, c.page_index ASC, c.id ASC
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
            lexical_rank=idx,
            lexical_score=1.0 / (1.0 + float(r["match_pos"])),
            extra_debug={"match_pos": int(r["match_pos"]), "case_sensitive": case_sensitive},
        )
        for idx, r in enumerate(rows, start=1)
    ]

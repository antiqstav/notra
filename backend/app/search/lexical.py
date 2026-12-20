import re
import uuid

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.extraction import normalize_search_text
from app.search.fusion import ChunkCandidate

_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "been", "by", "can", "did", "do", "does",
    "explain", "explained", "find", "for", "from", "how", "i", "in", "is", "it", "lecture",
    "me", "my", "notes", "of", "on", "or", "page", "show", "that", "the", "their", "there",
    "these", "this", "to", "was", "we", "were", "what", "when", "where", "which", "who",
    "why", "with", "would", "about", "discussed", "mention", "mentioned", "example",
}

_TECH_LITERAL_RE = re.compile(r"[A-Za-z0-9_]+\s*(?:==|!=|<=|>=|=)\s*[A-Za-z0-9_]+|[A-Za-z]+\([^)]+\)")


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _extract_quoted_phrases(query: str) -> list[str]:
    return [m.group(1).strip() for m in re.finditer(r'"([^"]+)"', query) if m.group(1).strip()]


def _extract_technical_literals(query: str) -> list[str]:
    return [m.group(0).strip() for m in _TECH_LITERAL_RE.finditer(query) if m.group(0).strip()]


def _build_or_fallback_tsquery(query: str) -> str | None:
    """
    Build a controlled OR-based tsquery string for natural-language questions that returned
    zero hits under strict AND matching, while preserving negation words and meaningful terms.
    """
    tokens = re.findall(r"[A-Za-z0-9_]+", query.lower())
    content = [t for t in tokens if len(t) >= 2 and t not in _STOPWORDS]
    if len(content) < 2:
        return None
    # Deduplicate preserving order
    seen: set[str] = set()
    unique: list[str] = []
    for t in content:
        if t not in seen:
            seen.add(t)
            unique.append(t)
    return " | ".join(unique[:12])


def _run_fts_config(
    db: Session,
    user_id: uuid.UUID,
    query: str,
    config: str,
    ts_col: str,
    limit: int,
    course_ids: list[uuid.UUID] | None,
    document_ids: list[uuid.UUID] | None,
    use_or_fallback: bool = False,
) -> list[ChunkCandidate]:
    where_clauses = [
        "d.user_id = :user_id",
        "d.deleted_at IS NULL",
        "g.status = 'active'",
    ]
    params: dict = {
        "user_id": user_id,
        "limit": limit,
    }
    if course_ids:
        where_clauses.append("d.course_id = ANY(:course_ids)")
        params["course_ids"] = course_ids
    if document_ids:
        where_clauses.append("d.id = ANY(:document_ids)")
        params["document_ids"] = document_ids

    if use_or_fallback:
        or_expr = _build_or_fallback_tsquery(query)
        if not or_expr:
            return []
        tsquery_sql = f"to_tsquery('{config}', :q)"
        params["q"] = or_expr
    else:
        tsquery_sql = f"websearch_to_tsquery('{config}', :q)"
        params["q"] = query

    where_sql = " AND ".join(where_clauses)
    sql = text(
        f"""
        WITH q AS (SELECT {tsquery_sql} AS tsq)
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
            ts_rank_cd(c.{ts_col}, q.tsq, 32) AS rank_score
        FROM chunks c
        JOIN index_generations g ON g.id = c.generation_id
        JOIN documents d ON d.id = c.document_id
        CROSS JOIN q
        WHERE {where_sql}
          AND q.tsq <> ''::tsquery
          AND c.{ts_col} @@ q.tsq
        ORDER BY rank_score DESC, c.id ASC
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
            lexical_score=float(r["rank_score"]),
            extra_debug={"lexical_config": config, "or_fallback": use_or_fallback},
        )
        for r in rows
    ]


def _run_literal_boost(
    db: Session,
    user_id: uuid.UUID,
    literals: list[str],
    limit: int,
    course_ids: list[uuid.UUID] | None,
    document_ids: list[uuid.UUID] | None,
) -> list[ChunkCandidate]:
    """Ensure exact technical literals (e.g. O(log n), x == 0) and quoted phrases enter lexical candidates."""
    if not literals:
        return []

    where_clauses = [
        "d.user_id = :user_id",
        "d.deleted_at IS NULL",
        "g.status = 'active'",
    ]
    params: dict = {"user_id": user_id, "limit": limit}
    if course_ids:
        where_clauses.append("d.course_id = ANY(:course_ids)")
        params["course_ids"] = course_ids
    if document_ids:
        where_clauses.append("d.id = ANY(:document_ids)")
        params["document_ids"] = document_ids

    lit_conditions = []
    for idx, lit in enumerate(literals[:4]):
        norm_lit = normalize_search_text(lit)
        if not norm_lit:
            continue
        pname = f"lit_{idx}"
        params[pname] = f"%{_escape_like(norm_lit)}%"
        lit_conditions.append(f"c.normalized_text LIKE :{pname} ESCAPE '\\'")

    if not lit_conditions:
        return []

    where_clauses.append("(" + " OR ".join(lit_conditions) + ")")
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
            c.char_end
        FROM chunks c
        JOIN index_generations g ON g.id = c.generation_id
        JOIN documents d ON d.id = c.document_id
        WHERE {" AND ".join(where_clauses)}
        ORDER BY c.page_index ASC, c.id ASC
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
            lexical_score=1.0,
            extra_debug={"literal_boost": True},
        )
        for r in rows
    ]


def run_lexical_search(
    db: Session,
    user_id: uuid.UUID,
    query: str,
    course_ids: list[uuid.UUID] | None = None,
    document_ids: list[uuid.UUID] | None = None,
) -> list[ChunkCandidate]:
    """
    PostgreSQL full-text retrieval using ts_rank_cd (not BM25):
    - English configuration (weighted title/heading/body) -> up to 40
    - Simple configuration (technical terms/identifiers) -> up to 40
    - Controlled OR fallback if strict query returns empty
    - Literal boost for quoted phrases and punctuation-sensitive code literals
    - Fused with RRF (k=60) and capped at 40 unique lexical chunks.
    """
    settings = get_settings()
    per_cfg = settings.lexical_candidates_per_config
    max_out = settings.lexical_max_candidates
    rrf_k = settings.rrf_k

    eng_list = _run_fts_config(db, user_id, query, "english", "tsv_english", per_cfg, course_ids, document_ids, False)
    if not eng_list:
        eng_list = _run_fts_config(db, user_id, query, "english", "tsv_english", per_cfg, course_ids, document_ids, True)

    sim_list = _run_fts_config(db, user_id, query, "simple", "tsv_simple", per_cfg, course_ids, document_ids, False)
    if not sim_list:
        sim_list = _run_fts_config(db, user_id, query, "simple", "tsv_simple", per_cfg, course_ids, document_ids, True)

    literals = _extract_quoted_phrases(query) + _extract_technical_literals(query)
    lit_list = _run_literal_boost(db, user_id, literals, per_cfg, course_ids, document_ids)

    # Fuse lexical lists with RRF (k=60)
    fused: dict[uuid.UUID, ChunkCandidate] = {}
    scores: dict[uuid.UUID, float] = {}
    best_rank: dict[uuid.UUID, int] = {}

    for lst in (eng_list, sim_list, lit_list):
        for rank, cand in enumerate(lst, start=1):
            if cand.chunk_id not in fused:
                fused[cand.chunk_id] = cand
                scores[cand.chunk_id] = 0.0
                best_rank[cand.chunk_id] = rank
            else:
                best_rank[cand.chunk_id] = min(best_rank[cand.chunk_id], rank)
            scores[cand.chunk_id] += 1.0 / (rrf_k + rank)

    ordered_ids = sorted(
        fused.keys(),
        key=lambda cid: (-scores[cid], best_rank[cid], str(cid)),
    )[:max_out]

    results: list[ChunkCandidate] = []
    for rank, cid in enumerate(ordered_ids, start=1):
        cand = fused[cid]
        cand.lexical_rank = rank
        cand.lexical_score = scores[cid]
        results.append(cand)
    return results

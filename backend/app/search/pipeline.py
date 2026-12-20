import hashlib
import re
import time
import uuid

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import get_settings
from app.ml.models import LocalModelRegistry, ModelUnavailableError, get_model_registry
from app.models import DocumentVersion, Page
from app.schemas import (
    PipelineTimingsMs,
    SearchRequest,
    SearchResponse,
    SearchResultItem,
    SupportingSpan,
)
from app.search.cache import get_query_cache
from app.search.exact_phrase import run_exact_phrase_search
from app.search.fusion import ChunkCandidate, reciprocal_rank_fusion
from app.search.lexical import run_lexical_search
from app.search.rerank import rerank_candidates
from app.search.semantic import run_semantic_search


def _active_generation_fingerprint(
    db: Session,
    user_id: uuid.UUID,
    course_ids: list[uuid.UUID] | None,
    document_ids: list[uuid.UUID] | None,
) -> str:
    """Compute a compact hash of all active generation IDs in the eligible corpus for cache scoping."""
    where_clauses = [
        "d.user_id = :user_id",
        "d.deleted_at IS NULL",
        "g.status = 'active'",
    ]
    params: dict = {"user_id": user_id}
    if course_ids:
        where_clauses.append("d.course_id = ANY(:course_ids)")
        params["course_ids"] = course_ids
    if document_ids:
        where_clauses.append("d.id = ANY(:document_ids)")
        params["document_ids"] = document_ids

    sql = text(
        f"""
        SELECT g.id::text
        FROM index_generations g
        JOIN documents d ON d.id = g.document_id
        WHERE {" AND ".join(where_clauses)}
        ORDER BY g.id ASC
        """
    )
    gen_ids = [r[0] for r in db.execute(sql, params).all()]
    return hashlib.sha256(",".join(gen_ids).encode("utf-8")).hexdigest()[:16]


_EXCERPT_STOPWORDS = {
    "a", "an", "and", "are", "as", "at", "be", "by", "did", "do", "does", "explain",
    "find", "for", "from", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or",
    "show", "that", "the", "this", "to", "was", "we", "what", "when", "where", "which",
    "who", "why", "with", "about", "lecture", "notes", "page",
}


def _find_match_span(text_val: str, query: str, case_sensitive: bool = False) -> tuple[int, int] | None:
    """Find the best exact phrase or keyword match position inside `text_val`."""
    cleaned = query.strip().strip('"').strip()
    if not cleaned or not text_val:
        return None

    flags = 0 if case_sensitive else re.IGNORECASE

    # 1. Exact query phrase match first
    m = re.search(re.escape(cleaned), text_val, flags)
    if m:
        return (m.start(), m.end())

    # 2. Longest meaningful query keyword match (word-boundary preferred for alphanumeric words)
    raw_terms = [t for t in re.findall(r"[A-Za-z0-9_]+(?:\([^)]*\))?|[A-Za-z0-9_]+", cleaned) if len(t) >= 2]
    terms = [t for t in raw_terms if t.lower() not in _EXCERPT_STOPWORDS] or raw_terms
    terms.sort(key=len, reverse=True)

    for term in terms:
        pat = rf"\b{re.escape(term)}\b" if term.isalnum() else re.escape(term)
        m = re.search(pat, text_val, flags)
        if m:
            return (m.start(), m.end())
    return None


def _center_excerpt_around_span(full_text: str, start: int, end: int, window_chars: int = 380) -> str:
    """Return a clean window centered around [start, end) without cutting words mid-token."""
    if len(full_text) <= window_chars:
        return full_text

    half = max(80, (window_chars - (end - start)) // 2)
    win_start = max(0, start - half)
    win_end = min(len(full_text), end + half)

    # Snap outward/inward to whitespace boundaries
    if win_start > 0:
        space = full_text.find(" ", win_start)
        if space != -1 and space < start:
            win_start = space + 1
    if win_end < len(full_text):
        space = full_text.rfind(" ", end, win_end)
        if space != -1 and space > end:
            win_end = space

    snippet = full_text[win_start:win_end].strip()
    prefix = "…" if win_start > 0 else ""
    suffix = "…" if win_end < len(full_text) else ""
    return f"{prefix}{snippet}{suffix}"


def _group_into_pages(
    db: Session,
    candidates: list[ChunkCandidate],
    query: str,
    case_sensitive: bool,
    limit: int,
    low_relevance_threshold: float | None,
    include_debug: bool,
) -> list[SearchResultItem]:
    """
    Group ranked chunks by (document_version_id, page_index), returning up to `limit`
    distinct pages. If the searched keyword/phrase exists on the page, center the excerpt
    directly on it; otherwise keep the best semantic excerpt as-is.
    """
    grouped: dict[tuple[uuid.UUID, int], list[ChunkCandidate]] = {}
    order: list[tuple[uuid.UUID, int]] = []

    for cand in candidates:
        key = (cand.document_version_id, cand.page_index)
        if key not in grouped:
            if len(order) >= limit:
                continue
            grouped[key] = [cand]
            order.append(key)
        elif len(grouped[key]) < 2:
            grouped[key].append(cand)

    # Fetch full canonical_text & source_format for the selected pages
    page_texts: dict[tuple[uuid.UUID, int], str] = {}
    ver_formats: dict[uuid.UUID, str] = {}
    if order:
        ver_ids = list({ver_id for ver_id, _ in order})
        pages = db.scalars(
            select(Page).where(Page.document_version_id.in_(ver_ids))
        ).all()
        for p in pages:
            page_texts[(p.document_version_id, p.page_index)] = p.canonical_text
        vers = db.scalars(
            select(DocumentVersion).where(DocumentVersion.id.in_(ver_ids))
        ).all()
        for v in vers:
            ver_formats[v.id] = v.source_format

    items: list[SearchResultItem] = []
    for key in order:
        chunks = grouped[key]
        primary = chunks[0]

        # Prefer a chunk on this page that literally contains the query if primary does not
        match_span = _find_match_span(primary.canonical_text, query, case_sensitive)
        if match_span is None and len(chunks) > 1:
            alt_span = _find_match_span(chunks[1].canonical_text, query, case_sensitive)
            if alt_span is not None:
                primary = chunks[1]
                match_span = alt_span

        if match_span is not None:
            display_excerpt = _center_excerpt_around_span(primary.canonical_text, match_span[0], match_span[1])
        else:
            full_page_text = page_texts.get(key, "")
            page_span = _find_match_span(full_page_text, query, case_sensitive) if full_page_text else None
            if page_span is not None:
                display_excerpt = _center_excerpt_around_span(full_page_text, page_span[0], page_span[1])
            else:
                display_excerpt = primary.canonical_text

        supporting = None
        if len(chunks) > 1:
            sec = chunks[1] if primary is chunks[0] else chunks[0]
            supporting = SupportingSpan(
                chunk_id=sec.chunk_id,
                char_start=sec.char_start,
                char_end=sec.char_end,
                excerpt=sec.canonical_text,
                heading_context=sec.heading_context,
            )

        relevance_label = "relevant"
        if (
            low_relevance_threshold is not None
            and primary.rerank_score is not None
            and primary.rerank_score < low_relevance_threshold
        ):
            relevance_label = "potentially_related"

        viewer_url = f"/api/documents/{primary.document_id}/versions/{primary.document_version_id}/file#page={primary.page_number}"
        debug_scores = None
        if include_debug:
            debug_scores = {
                "lexical_rank": primary.lexical_rank,
                "lexical_score": primary.lexical_score,
                "semantic_rank": primary.semantic_rank,
                "semantic_distance": primary.semantic_distance,
                "rrf_score": primary.rrf_score if primary.rrf_score else None,
                "rerank_score": primary.rerank_score,
            }

        items.append(
            SearchResultItem(
                document_id=primary.document_id,
                document_version_id=primary.document_version_id,
                generation_id=primary.generation_id,
                chunk_id=primary.chunk_id,
                document_title=primary.document_title,
                course_id=primary.course_id,
                source_format=ver_formats.get(primary.document_version_id, "pdf"),
                page_index=primary.page_index,
                page_number=primary.page_number,
                page_label=primary.page_label,
                heading_context=primary.heading_context,
                excerpt=display_excerpt,
                char_start=primary.char_start,
                char_end=primary.char_end,
                viewer_url=viewer_url,
                relevance_label=relevance_label,
                supporting_span=supporting,
                debug_scores=debug_scores,
            )
        )
    return items


def execute_search(
    db: Session,
    user_id: uuid.UUID,
    req: SearchRequest,
    registry: LocalModelRegistry | None = None,
    bypass_cache: bool = False,
    skip_rerank: bool = False,
) -> SearchResponse:
    t_total_start = time.perf_counter()
    settings = get_settings()
    reg = registry or get_model_registry()
    cache = get_query_cache(settings.query_cache_max_entries)

    # Validate query length upfront for smart / semantic modes so we never silently drop constraints
    if req.mode in ("smart", "semantic_only"):
        reg.validate_query_length(req.query)

    gen_fp = _active_generation_fingerprint(db, user_id, req.course_ids, req.document_ids)
    cache_key = (
        str(user_id),
        tuple(sorted(str(c) for c in (req.course_ids or []))),
        tuple(sorted(str(d) for d in (req.document_ids or []))),
        gen_fp,
        req.mode,
        req.case_sensitive,
        req.limit,
        req.include_debug,
        skip_rerank,
        settings.retrieval_version,
        settings.embedding_model,
        settings.reranker_model,
        req.query,
    )

    if not bypass_cache:
        cached = cache.get(cache_key)
        if cached is not None:
            cached.cache_hit = True
            return cached

    timings = PipelineTimingsMs()
    degraded_mode = False
    degraded_reasons: list[str] = []
    debug_meta: dict = {
        "rrf_k": settings.rrf_k,
        "lexical_max": settings.lexical_max_candidates,
        "semantic_max": settings.semantic_max_candidates,
        "fusion_top_k": settings.fusion_top_k,
        "fusion_max_chunks_per_page": settings.fusion_max_chunks_per_page,
        "active_generation_fingerprint": gen_fp,
    }

    final_candidates: list[ChunkCandidate] = []
    use_threshold: float | None = None

    if req.mode == "exact_phrase":
        t0 = time.perf_counter()
        final_candidates = run_exact_phrase_search(
            db,
            user_id,
            req.query,
            case_sensitive=req.case_sensitive,
            course_ids=req.course_ids,
            document_ids=req.document_ids,
        )
        timings.exact_phrase_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    elif req.mode == "lexical_only":
        t0 = time.perf_counter()
        final_candidates = run_lexical_search(db, user_id, req.query, req.course_ids, req.document_ids)
        timings.lexical_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    elif req.mode == "semantic_only":
        t0 = time.perf_counter()
        qvec = reg.embed_query(req.query)
        timings.query_embedding_ms = round((time.perf_counter() - t0) * 1000.0, 2)

        t1 = time.perf_counter()
        final_candidates = run_semantic_search(db, user_id, qvec, req.course_ids, req.document_ids)
        timings.semantic_ms = round((time.perf_counter() - t1) * 1000.0, 2)

    else:  # smart (full hybrid pipeline)
        t0 = time.perf_counter()
        lexical_cands = run_lexical_search(db, user_id, req.query, req.course_ids, req.document_ids)
        timings.lexical_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        debug_meta["lexical_candidates"] = len(lexical_cands)

        semantic_cands: list[ChunkCandidate] = []
        try:
            t1 = time.perf_counter()
            qvec = reg.embed_query(req.query)
            timings.query_embedding_ms = round((time.perf_counter() - t1) * 1000.0, 2)

            t2 = time.perf_counter()
            semantic_cands = run_semantic_search(db, user_id, qvec, req.course_ids, req.document_ids)
            timings.semantic_ms = round((time.perf_counter() - t2) * 1000.0, 2)
        except ModelUnavailableError as exc:
            degraded_mode = True
            degraded_reasons.append(f"Semantic retrieval unavailable: {exc}")
        debug_meta["semantic_candidates"] = len(semantic_cands)

        t3 = time.perf_counter()
        fused = reciprocal_rank_fusion(
            lexical=lexical_cands,
            semantic=semantic_cands,
            rrf_k=settings.rrf_k,
            top_k=settings.fusion_top_k,
            max_chunks_per_page=settings.fusion_max_chunks_per_page,
        )
        timings.fusion_ms = round((time.perf_counter() - t3) * 1000.0, 2)
        debug_meta["fused_candidates"] = len(fused)

        if skip_rerank or not fused:
            final_candidates = fused
        else:
            try:
                t4 = time.perf_counter()
                final_candidates, windowed_count = rerank_candidates(reg, req.query, fused)
                timings.rerank_ms = round((time.perf_counter() - t4) * 1000.0, 2)
                debug_meta["reranker_windowed_passages"] = windowed_count
                use_threshold = settings.low_relevance_rerank_threshold
            except ModelUnavailableError as exc:
                degraded_mode = True
                degraded_reasons.append(f"AI reranker unavailable (returning fused results): {exc}")
                final_candidates = fused

    results = _group_into_pages(
        db=db,
        candidates=final_candidates,
        query=req.query,
        case_sensitive=req.case_sensitive if req.mode == "exact_phrase" else False,
        limit=min(req.limit, settings.final_max_pages if req.mode == "smart" else req.limit),
        low_relevance_threshold=use_threshold,
        include_debug=req.include_debug,
    )
    timings.total_ms = round((time.perf_counter() - t_total_start) * 1000.0, 2)

    response = SearchResponse(
        query=req.query,
        mode=req.mode,
        results=results,
        degraded_mode=degraded_mode,
        degraded_reason="; ".join(degraded_reasons) if degraded_reasons else None,
        cache_hit=False,
        timings_ms=timings if req.include_debug else None,
        debug_metadata=debug_meta if req.include_debug else None,
    )

    if not bypass_cache and not degraded_mode:
        cache.put(cache_key, user_id, response)

    return response

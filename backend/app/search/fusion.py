from dataclasses import dataclass, field
import uuid


@dataclass
class ChunkCandidate:
    chunk_id: uuid.UUID
    document_id: uuid.UUID
    document_version_id: uuid.UUID
    generation_id: uuid.UUID
    course_id: uuid.UUID
    document_title: str
    page_index: int
    page_number: int
    page_label: str | None
    heading_context: str | None
    canonical_text: str
    normalized_text: str
    char_start: int
    char_end: int
    lexical_rank: int | None = None
    lexical_score: float | None = None
    semantic_rank: int | None = None
    semantic_distance: float | None = None
    rrf_score: float = 0.0
    rerank_score: float | None = None
    extra_debug: dict = field(default_factory=dict)


def reciprocal_rank_fusion(
    lexical: list[ChunkCandidate],
    semantic: list[ChunkCandidate],
    rrf_k: int = 60,
    top_k: int = 30,
    max_chunks_per_page: int = 2,
) -> list[ChunkCandidate]:
    """
    Combine lexical and semantic ranked lists with Reciprocal Rank Fusion:
        score(chunk) = sum(1 / (rrf_k + rank_in_list))
    - Ranks begin at 1; missing list contribution is 0.
    - Deduplicates by chunk_id with deterministic tie-breaking.
    - Limits each (document_version_id, page_index) to `max_chunks_per_page` best chunks.
    """
    by_id: dict[uuid.UUID, ChunkCandidate] = {}

    for rank, cand in enumerate(lexical, start=1):
        existing = by_id.get(cand.chunk_id)
        if existing is None:
            existing = ChunkCandidate(**{k: v for k, v in cand.__dict__.items() if k != "extra_debug"})
            existing.extra_debug = dict(cand.extra_debug)
            by_id[cand.chunk_id] = existing
        existing.lexical_rank = rank
        existing.lexical_score = cand.lexical_score
        existing.rrf_score += 1.0 / (rrf_k + rank)

    for rank, cand in enumerate(semantic, start=1):
        existing = by_id.get(cand.chunk_id)
        if existing is None:
            existing = ChunkCandidate(**{k: v for k, v in cand.__dict__.items() if k != "extra_debug"})
            existing.extra_debug = dict(cand.extra_debug)
            by_id[cand.chunk_id] = existing
        existing.semantic_rank = rank
        existing.semantic_distance = cand.semantic_distance
        existing.rrf_score += 1.0 / (rrf_k + rank)

    # Deterministic tie-breaking: highest RRF score, then lowest best rank, then chunk_id
    def sort_key(c: ChunkCandidate):
        best_rank = min(r for r in (c.lexical_rank, c.semantic_rank) if r is not None)
        return (-c.rrf_score, best_rank, str(c.chunk_id))

    ordered = sorted(by_id.values(), key=sort_key)

    selected: list[ChunkCandidate] = []
    per_page_counts: dict[tuple[uuid.UUID, int], int] = {}
    for cand in ordered:
        page_key = (cand.document_version_id, cand.page_index)
        cnt = per_page_counts.get(page_key, 0)
        if cnt >= max_chunks_per_page:
            continue
        per_page_counts[page_key] = cnt + 1
        selected.append(cand)
        if len(selected) >= top_k:
            break

    return selected

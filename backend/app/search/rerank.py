from app.ml.models import LocalModelRegistry
from app.search.fusion import ChunkCandidate


def _build_rerank_passage(cand: ChunkCandidate) -> str:
    parts: list[str] = []
    if cand.document_title:
        parts.append(f"Document: {cand.document_title}")
    if cand.heading_context:
        parts.append(f"Heading: {cand.heading_context}")
    parts.append(cand.canonical_text)
    return "\n".join(parts)


def rerank_candidates(
    registry: LocalModelRegistry,
    query: str,
    candidates: list[ChunkCandidate],
) -> tuple[list[ChunkCandidate], int]:
    """
    Score candidate passages with cross-encoder/ms-marco-MiniLM-L6-v2.
    Returns (reranked_candidates, windowed_count).
    Deterministic tie-breaking: rerank_score DESC, rrf_score DESC, chunk_id ASC.
    """
    if not candidates:
        return [], 0

    passages = [_build_rerank_passage(c) for c in candidates]
    scores, windowed_count = registry.rerank(query, passages)

    for cand, score in zip(candidates, scores):
        cand.rerank_score = score

    ordered = sorted(
        candidates,
        key=lambda c: (
            -(c.rerank_score if c.rerank_score is not None else float("-inf")),
            -c.rrf_score,
            str(c.chunk_id),
        ),
    )
    return ordered, windowed_count

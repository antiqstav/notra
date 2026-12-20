"""Semantic topic extraction for indexed documents using chunk embeddings."""
import re
import uuid

import numpy as np
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ml.models import LocalModelRegistry, ModelUnavailableError, get_model_registry
from app.models import Chunk, IndexGeneration

_PREFIX_RE = re.compile(
    r"^(?:lecture|section|chapter|unit|week|module|part)\s*\d*[\s:.\-–—]+",
    re.IGNORECASE,
)
_SPLIT_RE = re.compile(r"\s*(?:,|;|/|\band\b|\b&\b)\s*", re.IGNORECASE)
_CLEAN_RE = re.compile(r"\s+")


def _clean_phrase(raw: str) -> str:
    txt = _PREFIX_RE.sub("", raw.strip())
    txt = _CLEAN_RE.sub(" ", txt).strip(" .:-–—")
    return txt


def _extract_candidate_phrases(chunks: list[Chunk]) -> list[str]:
    """Collect candidate topic phrases from headings first, then opening lines of chunks."""
    seen: set[str] = set()
    candidates: list[str] = []

    def add_cand(phrase: str) -> None:
        cleaned = _clean_phrase(phrase)
        if not cleaned or len(cleaned) < 3 or len(cleaned) > 58:
            return
        # Skip cover/boilerplate lines
        low = cleaned.lower()
        if any(skip in low for skip in ("cover", "fall semester", "spring term", "department of", "handout packet")):
            return
        if low not in seen:
            seen.add(low)
            candidates.append(cleaned)

    for c in chunks:
        if c.heading_context:
            full = _clean_phrase(c.heading_context)
            parts = [p.strip() for p in _SPLIT_RE.split(full) if p.strip()]
            if 1 < len(parts) <= 3:
                for p in parts:
                    add_cand(p)
            else:
                add_cand(full)

    # Fallback if PDF had no detected headings: take first short sentence/line from chunks
    if len(candidates) < 3:
        for c in chunks:
            first_line = c.canonical_text.strip().splitlines()[0] if c.canonical_text.strip() else ""
            first_sent = re.split(r"[.!?]", first_line)[0].strip()
            words = first_sent.split()
            if 2 <= len(words) <= 7:
                add_cand(first_sent)

    return candidates[:20]


def compute_semantic_topics(
    db: Session,
    generation_id: uuid.UUID,
    max_topics: int = 4,
    registry: LocalModelRegistry | None = None,
) -> list[str]:
    """
    Compute general topics covered by a document generation by ranking candidate topic
    phrases against the document's L2-normalized semantic centroid embedding.
    """
    chunks = db.scalars(
        select(Chunk)
        .where(Chunk.generation_id == generation_id)
        .order_by(Chunk.page_index.asc(), Chunk.chunk_index.asc())
    ).all()
    if not chunks:
        return []

    candidates = _extract_candidate_phrases(chunks)
    if not candidates:
        return []

    vectors = [np.asarray(c.embedding, dtype=np.float32) for c in chunks if c.embedding is not None]
    if not vectors or len(candidates) <= max_topics:
        return candidates[:max_topics]

    centroid = np.mean(np.stack(vectors, axis=0), axis=0)
    norm = float(np.linalg.norm(centroid))
    if norm <= 0:
        return candidates[:max_topics]
    centroid = centroid / norm

    reg = registry or get_model_registry()
    try:
        cand_vecs = np.asarray(reg.embed_passages(candidates), dtype=np.float32)
        sims = cand_vecs @ centroid
        # MMR-style diversity selection so topics cover distinct themes across the document
        selected_indices: list[int] = []
        remaining = list(range(len(candidates)))
        while remaining and len(selected_indices) < max_topics:
            best_i = None
            best_score = -1e9
            for i in remaining:
                rel = float(sims[i])
                if not selected_indices:
                    score = rel
                else:
                    max_dup = max(float(cand_vecs[i] @ cand_vecs[j]) for j in selected_indices)
                    score = 0.65 * rel - 0.35 * max_dup
                if score > best_score:
                    best_score = score
                    best_i = i
            if best_i is None:
                break
            selected_indices.append(best_i)
            remaining.remove(best_i)
        return [candidates[i] for i in selected_indices]
    except ModelUnavailableError:
        return candidates[:max_topics]


def get_or_compute_generation_topics(
    db: Session,
    gen: IndexGeneration | None,
    max_topics: int = 4,
) -> list[str]:
    if gen is None or gen.status != "active":
        return []
    snap = gen.config_snapshot or {}
    existing = snap.get("topics")
    if isinstance(existing, list) and existing:
        return [str(t) for t in existing[:max_topics]]

    topics = compute_semantic_topics(db, gen.id, max_topics=max_topics)
    if topics:
        new_snap = dict(snap)
        new_snap["topics"] = topics
        gen.config_snapshot = new_snap
        db.commit()
    return topics

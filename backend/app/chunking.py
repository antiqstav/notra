from dataclasses import dataclass
import re
from typing import Protocol

from app.extraction import ExtractedBlock, ExtractedPage, normalize_search_text


class TokenCounter(Protocol):
    def count_tokens(self, text: str) -> int: ...


class FallbackWhitespaceTokenizer:
    """Deterministic fallback token counter used when HF tokenizer is not yet loaded."""

    _SPLIT_RE = re.compile(r"\w+|[^\w\s]", re.UNICODE)

    def count_tokens(self, text: str) -> int:
        if not text:
            return 0
        # WordPiece splits roughly ~1.25 tokens per word/symbol
        raw = len(self._SPLIT_RE.findall(text))
        return max(1, int(round(raw * 1.15)))


class HFTokenCounter:
    """Wraps a HuggingFace tokenizer (e.g., BAAI/bge-small-en-v1.5) for exact token counts."""

    def __init__(self, tokenizer):
        self._tokenizer = tokenizer

    def count_tokens(self, text: str) -> int:
        if not text:
            return 0
        return len(self._tokenizer.encode(text, add_special_tokens=False))


@dataclass
class PageChunk:
    page_index: int
    page_number: int
    page_label: str | None
    chunk_index: int
    heading_context: str | None
    canonical_text: str
    normalized_text: str
    char_start: int
    char_end: int
    token_count: int


_SENTENCE_BOUNDARY_RE = re.compile(r"(?<=[.!?])\s+|\n+")


def _split_oversized_block(
    page_canonical: str,
    block: ExtractedBlock,
    tokenizer: TokenCounter,
    max_body_tokens: int,
    overlap_tokens: int,
) -> list[tuple[int, int]]:
    """
    Split an oversized block into sub-spans [start, end) into page_canonical
    while preserving exact offsets and bounded token counts.
    """
    text = page_canonical[block.char_start : block.char_end]
    if tokenizer.count_tokens(text) <= max_body_tokens:
        return [(block.char_start, block.char_end)]

    # Build atomic segments (sentences or lines) with exact relative offsets
    segments: list[tuple[int, int]] = []
    pos = 0
    for m in _SENTENCE_BOUNDARY_RE.finditer(text):
        seg_end = m.start()
        if seg_end > pos:
            segments.append((pos, seg_end))
        pos = m.end()
    if pos < len(text):
        segments.append((pos, len(text)))

    # Further split any single segment that still exceeds max_body_tokens by words
    refined: list[tuple[int, int]] = []
    for s_start, s_end in segments:
        seg_txt = text[s_start:s_end]
        if tokenizer.count_tokens(seg_txt) <= max_body_tokens:
            refined.append((s_start, s_end))
        else:
            words = list(re.finditer(r"\S+", seg_txt))
            if not words:
                continue
            cur_start = s_start + words[0].start()
            cur_end = s_start + words[0].end()
            for w in words[1:]:
                cand_end = s_start + w.end()
                if tokenizer.count_tokens(text[cur_start:cand_end]) <= max_body_tokens:
                    cur_end = cand_end
                else:
                    refined.append((cur_start, cur_end))
                    cur_start = s_start + w.start()
                    cur_end = cand_end
            refined.append((cur_start, cur_end))

    spans: list[tuple[int, int]] = []
    i = 0
    while i < len(refined):
        start_rel = refined[i][0]
        end_rel = refined[i][1]
        j = i + 1
        while j < len(refined):
            cand_end = refined[j][1]
            if tokenizer.count_tokens(text[start_rel:cand_end]) <= max_body_tokens:
                end_rel = cand_end
                j += 1
            else:
                break
        spans.append((block.char_start + start_rel, block.char_start + end_rel))
        if j >= len(refined):
            break

        # Step back for overlap without causing an infinite loop
        next_i = j
        if overlap_tokens > 0:
            back = j - 1
            while back > i:
                ov_text = text[refined[back][0] : end_rel]
                if tokenizer.count_tokens(ov_text) >= overlap_tokens:
                    break
                back -= 1
            if back > i:
                next_i = back
        i = next_i

    return spans


def chunk_page(
    page: ExtractedPage,
    tokenizer: TokenCounter | None = None,
    target_tokens: int = 300,
    overlap_tokens: int = 40,
    model_max_tokens: int = 512,
) -> list[PageChunk]:
    """
    Create paragraph-oriented chunks strictly within a single page.
    - Keeps exact [char_start, char_end) offsets into page.canonical_text.
    - Stores headings separately in `heading_context`; never mutates quoted spans.
    - Respects model_max_tokens (counting heading prefix + 4 special/separator tokens).
    - Never merges blocks across distinct PDF columns.
    """
    if not page.canonical_text.strip() or not page.blocks:
        return []

    tok = tokenizer or FallbackWhitespaceTokenizer()
    special_reserve = 6  # [CLS], [SEP], heading separator

    # Group blocks into column-respecting units, tracking active heading context
    units: list[tuple[int, int, str | None, int]] = []  # (char_start, char_end, heading_context, column_index)
    current_heading: str | None = None

    for block in page.blocks:
        if block.is_heading:
            current_heading = block.text.strip()
            # Keep heading-only pages searchable if no body follows; handled below
            continue

        heading_tokens = tok.count_tokens(current_heading) if current_heading else 0
        # Ensure body + heading + special tokens fits strictly inside model_max_tokens
        max_body_tokens = max(64, min(target_tokens, model_max_tokens - heading_tokens - special_reserve))
        sub_spans = _split_oversized_block(
            page.canonical_text,
            block,
            tok,
            max_body_tokens=max_body_tokens,
            overlap_tokens=overlap_tokens,
        )
        for s_start, s_end in sub_spans:
            units.append((s_start, s_end, current_heading, block.column_index))

    # If the page had only headings (e.g., cover or section divider slide), index them as one chunk
    if not units:
        first_start = page.blocks[0].char_start
        last_end = page.blocks[-1].char_end
        canonical = page.canonical_text[first_start:last_end]
        return [
            PageChunk(
                page_index=page.page_index,
                page_number=page.page_number,
                page_label=page.page_label,
                chunk_index=0,
                heading_context=None,
                canonical_text=canonical,
                normalized_text=normalize_search_text(canonical),
                char_start=first_start,
                char_end=last_end,
                token_count=tok.count_tokens(canonical),
            )
        ]

    # Greedily pack adjacent units in the same column & heading up to target_tokens
    chunks: list[PageChunk] = []
    i = 0
    while i < len(units):
        start_c, end_c, heading, col_idx = units[i]
        heading_tokens = tok.count_tokens(heading) if heading else 0
        budget = max(64, min(target_tokens, model_max_tokens - heading_tokens - special_reserve))

        j = i + 1
        while j < len(units):
            n_start, n_end, n_heading, n_col = units[j]
            if n_col != col_idx or n_heading != heading:
                break
            cand_text = page.canonical_text[start_c:n_end]
            if tok.count_tokens(cand_text) <= budget:
                end_c = n_end
                j += 1
            else:
                break

        canonical = page.canonical_text[start_c:end_c]
        token_count = tok.count_tokens(canonical)
        chunks.append(
            PageChunk(
                page_index=page.page_index,
                page_number=page.page_number,
                page_label=page.page_label,
                chunk_index=len(chunks),
                heading_context=heading,
                canonical_text=canonical,
                normalized_text=normalize_search_text(canonical),
                char_start=start_c,
                char_end=end_c,
                token_count=token_count,
            )
        )

        if j >= len(units):
            break

        # Apply overlap within the same column & heading if beneficial
        next_i = j
        if overlap_tokens > 0 and units[j][3] == col_idx and units[j][2] == heading:
            back = j - 1
            while back > i:
                ov_txt = page.canonical_text[units[back][0] : end_c]
                if tok.count_tokens(ov_txt) >= overlap_tokens:
                    break
                back -= 1
            if back > i:
                next_i = back
        i = next_i

    return chunks

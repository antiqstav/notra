from pathlib import Path
import uuid

from app.chunking import FallbackWhitespaceTokenizer, chunk_page
from app.extraction import extract_pdf_pages
from app.search.fusion import ChunkCandidate, reciprocal_rank_fusion
from scripts.generate_demo_corpus import generate_corpus


def test_cover_page_physical_number_and_label(tmp_path: Path):
    items = generate_corpus(tmp_path)
    alg_pdf = next(Path(i["path"]) for i in items if i["slug"] == "cs301_algorithms")

    pages = extract_pdf_pages(alg_pdf)
    assert len(pages) == 5

    # Physical page 1 is cover page labeled "i"
    assert pages[0].page_index == 0
    assert pages[0].page_number == 1
    assert pages[0].page_label == "i"

    # Physical page 2 is Lecture 1 (BFS) labeled "1"
    assert pages[1].page_index == 1
    assert pages[1].page_number == 2
    assert pages[1].page_label == "1"
    assert "Breadth-First Search (BFS)" in pages[1].canonical_text
    assert "x == 0" in pages[1].canonical_text
    assert "x = 0" in pages[1].canonical_text

    # Physical page 5 is image-only placeholder -> flagged explicitly
    assert pages[4].page_index == 4
    assert pages[4].page_number == 5
    assert pages[4].extraction_status == "empty"
    assert "OCR is not supported" in (pages[4].extraction_warning or "")


def test_chunk_offsets_match_canonical_text_and_separate_heading(tmp_path: Path):
    items = generate_corpus(tmp_path)
    alg_pdf = next(Path(i["path"]) for i in items if i["slug"] == "cs301_algorithms")
    pages = extract_pdf_pages(alg_pdf)

    tok = FallbackWhitespaceTokenizer()
    chunks = chunk_page(pages[1], tokenizer=tok, target_tokens=120, overlap_tokens=20, model_max_tokens=512)
    assert len(chunks) >= 1

    for c in chunks:
        # Exact slice invariant into canonical_text BEFORE normalization or heading prepending
        assert pages[1].canonical_text[c.char_start : c.char_end] == c.canonical_text
        assert c.page_index == 1
        assert c.page_number == 2
        assert c.page_label == "1"
        # Heading stored separately, not duplicated into the body slice
        if c.heading_context:
            assert "Breadth-First Search" in c.heading_context
            assert not c.canonical_text.startswith(c.heading_context)


def test_rrf_fusion_determinism_and_page_cap():
    doc_id = uuid.uuid4()
    ver_id = uuid.uuid4()
    gen_id = uuid.uuid4()
    course_id = uuid.uuid4()

    def make_cand(page_idx: int, idx: int) -> ChunkCandidate:
        return ChunkCandidate(
            chunk_id=uuid.UUID(int=idx),
            document_id=doc_id,
            document_version_id=ver_id,
            generation_id=gen_id,
            course_id=course_id,
            document_title="Algorithms",
            page_index=page_idx,
            page_number=page_idx + 1,
            page_label=str(page_idx + 1),
            heading_context=None,
            canonical_text=f"chunk {idx}",
            normalized_text=f"chunk {idx}",
            char_start=0,
            char_end=7,
        )

    # 3 chunks on page 0, 1 chunk on page 1
    c1, c2, c3, c4 = make_cand(0, 1), make_cand(0, 2), make_cand(0, 3), make_cand(1, 4)
    fused = reciprocal_rank_fusion(
        lexical=[c1, c2, c3, c4],
        semantic=[c2, c1, c3, c4],
        rrf_k=60,
        top_k=30,
        max_chunks_per_page=2,
    )
    # Page 0 must be capped at 2 chunks; page 1's chunk must survive
    page0_chunks = [c for c in fused if c.page_index == 0]
    page1_chunks = [c for c in fused if c.page_index == 1]
    assert len(page0_chunks) == 2
    assert len(page1_chunks) == 1
    assert fused[0].rrf_score == (1.0 / 61 + 1.0 / 62)

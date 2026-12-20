"""
End-to-end integration tests against PostgreSQL + pgvector.
Requires DATABASE_URL pointing to a migrated PostgreSQL+pgvector database.
"""
from pathlib import Path
import uuid

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select, text

from app.database import SessionLocal
from app.main import app
from app.ml.models import ModelUnavailableError
from app.models import Chunk, IndexGeneration, Job, User
from app.schemas import SearchRequest
from app.search.pipeline import execute_search
from app.worker.jobs import run_one_job
from scripts.generate_demo_corpus import generate_corpus


def _db_available() -> bool:
    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
            return True
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _db_available(),
    reason="PostgreSQL + pgvector database is not running or not migrated.",
)


@pytest.fixture
def demo_pdfs(tmp_path: Path) -> dict[str, Path]:
    items = generate_corpus(tmp_path)
    return {item["slug"]: Path(item["path"]) for item in items}


def _create_user_token() -> tuple[uuid.UUID, str]:
    tok = f"test-token-{uuid.uuid4().hex}"
    with SessionLocal() as db:
        u = User(email=f"{tok}@notra.local", display_name="Test Student", api_token=tok)
        db.add(u)
        db.commit()
        db.refresh(u)
        return u.id, tok


def test_full_pipeline_exact_phrase_isolation_replacement_and_deletion(demo_pdfs: dict[str, Path]):
    client = TestClient(app)
    user_a_id, token_a = _create_user_token()
    _user_b_id, token_b = _create_user_token()
    headers_a = {"X-API-Token": token_a}
    headers_b = {"X-API-Token": token_b}

    # 1. Create courses and upload PDFs for User A
    c_cs = client.post("/api/courses", json={"code": "CS301", "name": "Algorithms"}, headers=headers_a)
    assert c_cs.status_code == 201
    cs_id = c_cs.json()["id"]

    c_math = client.post("/api/courses", json={"code": "MATH204", "name": "Logic & Calc"}, headers=headers_a)
    assert c_math.status_code == 201
    math_id = c_math.json()["id"]

    with open(demo_pdfs["cs301_algorithms"], "rb") as f:
        up1 = client.post(
            "/api/documents",
            data={"course_id": cs_id, "title": "CS301 Algorithms Lecture Notes"},
            files={"file": ("cs301_algorithms.pdf", f, "application/pdf")},
            headers=headers_a,
        )
    assert up1.status_code == 201
    alg_doc_id = up1.json()["document"]["id"]

    with open(demo_pdfs["math204_multivariable_and_logic"], "rb") as f:
        up2 = client.post(
            "/api/documents",
            data={"course_id": math_id, "title": "MATH204 Calculus and Logic Notes"},
            files={"file": ("math204.pdf", f, "application/pdf")},
            headers=headers_a,
        )
    assert up2.status_code == 201

    # Run durable worker to extract, chunk, and embed both documents
    processed = 0
    while run_one_job(worker_id="pytest-worker"):
        processed += 1
    assert processed >= 2

    # 2. Verify cover-page physical page 2 (label "1") for BFS in Smart Search
    res_bfs = client.post(
        "/api/search",
        json={"query": "Where did we explain why BFS finds shortest paths?", "mode": "smart", "include_debug": True},
        headers=headers_a,
    )
    assert res_bfs.status_code == 200
    body = res_bfs.json()
    assert len(body["results"]) >= 1
    top = body["results"][0]
    assert top["document_id"] == alg_doc_id
    assert top["page_index"] == 1
    assert top["page_number"] == 2
    assert top["page_label"] == "1"

    # Authorized PDF streaming works for owner, blocked (404) for User B
    pdf_ok = client.get(
        f"/api/documents/{top['document_id']}/versions/{top['document_version_id']}/file",
        headers=headers_a,
    )
    assert pdf_ok.status_code == 200
    assert pdf_ok.content.startswith(b"%PDF")

    pdf_denied = client.get(
        f"/api/documents/{top['document_id']}/versions/{top['document_version_id']}/file",
        headers=headers_b,
    )
    assert pdf_denied.status_code == 404

    # User B gets zero search results (strict user isolation, no cache leakage)
    res_b = client.post(
        "/api/search",
        json={"query": "Where did we explain why BFS finds shortest paths?", "mode": "smart"},
        headers=headers_b,
    )
    assert res_b.status_code == 200
    assert res_b.json()["results"] == []

    # 3. Exact-phrase & technical-literal tests: BFS, O(log n), x == 0 vs x = 0, necessary vs sufficient
    for phrase, expected_page in [
        ("BFS", 2),
        ("O(log n)", 3),
        ("x == 0", 2),
        ("x = 0", 2),
        ("necessary versus sufficient", 2),
    ]:
        r = client.post(
            "/api/search",
            json={"query": phrase, "mode": "exact_phrase"},
            headers=headers_a,
        )
        assert r.status_code == 200
        items = r.json()["results"]
        assert len(items) >= 1, f"Expected match for exact phrase: {phrase}"
        assert items[0]["page_number"] == expected_page

    # Case-sensitive literal distinguishes BFS from lowercase bfs
    r_case = client.post(
        "/api/search",
        json={"query": "bfs", "mode": "exact_phrase", "case_sensitive": True},
        headers=headers_a,
    )
    assert r_case.status_code == 200
    assert all("bfs" in item["excerpt"] for item in r_case.json()["results"])

    # Empty result allowed when exact phrase does not exist
    r_none = client.post(
        "/api/search",
        json={"query": "nonexistent_quantum_phrase_xyz", "mode": "exact_phrase"},
        headers=headers_a,
    )
    assert r_none.status_code == 200
    assert r_none.json()["results"] == []

    # 4. Overlong query rejected clearly (HTTP 400)
    long_q = " ".join(["algorithm"] * 220)
    r_long = client.post("/api/search", json={"query": long_q, "mode": "smart"}, headers=headers_a)
    assert r_long.status_code == 400

    # 5. Degraded mode when AI models fail at runtime still returns lexical results
    class BrokenRegistry:
        def validate_query_length(self, _q):
            return 3

        def embed_query(self, _q):
            raise ModelUnavailableError("simulated embedder outage")

        def rerank(self, _q, _p):
            raise ModelUnavailableError("simulated reranker outage")

    with SessionLocal() as db:
        degraded = execute_search(
            db,
            user_a_id,
            SearchRequest(query="BFS shortest paths", mode="smart", include_debug=True),
            registry=BrokenRegistry(),
            bypass_cache=True,
        )
        assert degraded.degraded_mode is True
        assert len(degraded.results) >= 1

    # 6. Replacement keeps previous generation searchable until worker publishes atomically
    with open(demo_pdfs["cs301_algorithms"], "rb") as f:
        rep = client.post(
            f"/api/documents/{alg_doc_id}/replace",
            files={"file": ("cs301_v2.pdf", f, "application/pdf")},
            headers=headers_a,
        )
    assert rep.status_code == 200
    new_gen_id = rep.json()["generation_id"]

    # Before worker runs, old version is still searchable!
    still_there = client.post("/api/search", json={"query": "BFS", "mode": "exact_phrase"}, headers=headers_a)
    assert len(still_there.json()["results"]) >= 1

    # Run worker -> publishes v2 atomically
    assert run_one_job(worker_id="pytest-worker") is True
    with SessionLocal() as db:
        g = db.get(IndexGeneration, uuid.UUID(new_gen_id))
        assert g is not None and g.status == "active"

    # 7. Deletion excludes document immediately from search, cache, and file access
    del_res = client.delete(f"/api/documents/{alg_doc_id}", headers=headers_a)
    assert del_res.status_code == 204

    after_del = client.post(
        "/api/search",
        json={"query": "Where did we explain why BFS finds shortest paths?", "mode": "smart"},
        headers=headers_a,
    )
    assert all(item["document_id"] != alg_doc_id for item in after_del.json()["results"])

    pdf_after_del = client.get(
        f"/api/documents/{top['document_id']}/versions/{top['document_version_id']}/file",
        headers=headers_a,
    )
    assert pdf_after_del.status_code == 404

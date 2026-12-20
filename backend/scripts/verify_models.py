"""Verify local CPU loading, normalization, and resolved revisions for Notra's AI models."""
import math
import time

from app.ml.models import get_model_registry


def main() -> None:
    reg = get_model_registry()

    t0 = time.perf_counter()
    reg.load_embedder()
    embed_load_ms = round((time.perf_counter() - t0) * 1000, 1)

    t1 = time.perf_counter()
    reg.load_reranker()
    rerank_load_ms = round((time.perf_counter() - t1) * 1000, 1)

    q = "Why does BFS find shortest paths in unweighted graphs?"
    passages = [
        "Breadth-First Search explores vertices layer by layer using a FIFO queue, guaranteeing minimum edges.",
        "Opportunity cost is the value of the next best alternative forgone in economics.",
    ]

    qvec = reg.embed_query(q)
    pvecs = reg.embed_passages(passages)
    assert len(qvec) == 384, f"Expected 384-dim, got {len(qvec)}"
    q_norm = math.sqrt(sum(v * v for v in qvec))
    assert abs(q_norm - 1.0) < 1e-3, f"Query vector not normalized: {q_norm}"

    sim_bfs = sum(a * b for a, b in zip(qvec, pvecs[0]))
    sim_econ = sum(a * b for a, b in zip(qvec, pvecs[1]))
    assert sim_bfs > sim_econ, f"Expected BFS similarity ({sim_bfs}) > Econ ({sim_econ})"

    scores, windowed = reg.rerank(q, passages)
    assert scores[0] > scores[1], f"Expected BFS rerank ({scores[0]}) > Econ ({scores[1]})"

    print("Embedding status:", reg.embedding_status().to_dict(), f"(loaded in {embed_load_ms} ms)")
    print("Reranker status:", reg.reranker_status().to_dict(), f"(loaded in {rerank_load_ms} ms)")
    print(f"Cosine similarity: BFS={sim_bfs:.4f} vs Econ={sim_econ:.4f}")
    print(f"Reranker scores:   BFS={scores[0]:.4f} vs Econ={scores[1]:.4f} (windowed={windowed})")


if __name__ == "__main__":
    main()

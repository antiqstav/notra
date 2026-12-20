# Notra — Search Quality & Performance Evaluation Report

- **Generated:** 2026-12-19T20:05:15.313959+00:00
- **Hardware:** arm64 / Darwin (arm)
- **Embedding model:** `BAAI/bge-small-en-v1.5` (revision: `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a`)
- **Reranker model:** `cross-encoder/ms-marco-MiniLM-L6-v2` (revision: `233902d25c440f23af6f7d6e94d2946bac0bee0a`)
- **Cold model load:** 2410.93 ms
- **Pipeline config:** `rrf_k=60`, `lexical_max=40`, `semantic_max=40`, `fusion_top_k=30`, `max_chunks_per_page=2`, `chunk_target=300`, `chunk_overlap=40`
- **Corpus:** 4 PDFs, 14 chunks, 88701 bytes, ingested in 0.69 s

## Dev Split

| Mode | Answerable | Hit@5 | MRR@5 | Unanswerable Weak/Empty | Total p50 (ms) | Total p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `lexical_only` | 17 | 1.000 | 1.000 | 0/3 | 1.23 | 1.65 |
| `semantic_only` | 17 | 1.000 | 0.931 | 0/3 | 10.62 | 11.57 |
| `hybrid_no_rerank` | 17 | 1.000 | 1.000 | 0/3 | 10.97 | 12.81 |
| `hybrid_rerank` | 17 | 1.000 | 1.000 | 3/3 | 198.77 | 218.46 |

## Held Out Split

| Mode | Answerable | Hit@5 | MRR@5 | Unanswerable Weak/Empty | Total p50 (ms) | Total p95 (ms) |
|---|---:|---:|---:|---:|---:|---:|
| `lexical_only` | 21 | 1.000 | 1.000 | 2/3 | 1.02 | 1.17 |
| `semantic_only` | 21 | 0.952 | 0.952 | 0/3 | 12.93 | 15.21 |
| `hybrid_no_rerank` | 21 | 1.000 | 1.000 | 0/3 | 13.28 | 16.3 |
| `hybrid_rerank` | 21 | 1.000 | 1.000 | 3/3 | 204.15 | 213.55 |

### Held-Out Breakdown by Query Category (Hit@5 / MRR@5)

| Category | n | Lexical | Semantic | Hybrid (no rerank) | Hybrid + Rerank |
|---|---:|---:|---:|---:|---:|
| `ambiguous` | 2 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 |
| `exact_term` | 6 | 1.00 / 1.00 | 0.83 / 0.83 | 1.00 / 1.00 | 1.00 / 1.00 |
| `paraphrase` | 11 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 |
| `technical_literal` | 2 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 | 1.00 / 1.00 |

### Held-Out Stage Latencies for Hybrid + Rerank (ms)

| Stage | p50 (ms) | p95 (ms) |
|---|---:|---:|
| `lexical_ms` | 1.11 | 1.37 |
| `query_embedding_ms` | 12.96 | 15.82 |
| `semantic_ms` | 0.6 | 0.68 |
| `fusion_ms` | 0.05 | 0.05 |
| `rerank_ms` | 190.1 | 196.79 |
| `total_ms` | 204.15 | 213.55 |

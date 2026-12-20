"""
Stage 5 Evaluation Harness for Notra.

Evaluates:
  - lexical_only
  - semantic_only
  - hybrid_no_rerank (RRF fusion without cross-encoder)
  - hybrid_rerank (full Smart Search pipeline)

Computes Hit@5, MRR@5 over distinct pages, unanswerable/low-relevance calibration,
exact-phrase correctness, warm & cold latency percentiles (p50/p95), ingestion throughput,
and writes eval/EVALUATION_REPORT.md.
"""
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import platform
import statistics
import sys
import time
import uuid

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.ml.models import get_model_registry  # noqa: E402
from app.models import Chunk, Course, Document, DocumentVersion, IndexGeneration, User  # noqa: E402
from app.schemas import SearchRequest  # noqa: E402
from app.search.pipeline import execute_search  # noqa: E402
from app.storage import PrivatePDFStorage  # noqa: E402
from app.worker.jobs import enqueue_index_job, run_one_job  # noqa: E402
from scripts.generate_demo_corpus import generate_corpus  # noqa: E402


def percentile(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((p / 100.0) * (len(ordered) - 1)))))
    return round(ordered[idx], 2)


def ingest_demo_corpus(storage: PrivatePDFStorage):
    corpus_dir = ROOT / "data" / "demo_corpus"
    docs_meta = generate_corpus(corpus_dir)

    eval_email = f"eval-{uuid.uuid4().hex[:8]}@notra.local"
    slug_to_doc_id: dict[str, uuid.UUID] = {}
    doc_id_to_slug: dict[uuid.UUID, str] = {}

    t0 = time.perf_counter()
    with SessionLocal() as db:
        user = User(email=eval_email, display_name="Eval Runner", api_token=f"eval-{uuid.uuid4().hex}")
        db.add(user)
        db.flush()
        user_id = user.id

        courses_by_code: dict[str, uuid.UUID] = {}
        for item in docs_meta:
            code = item["course_code"]
            if code not in courses_by_code:
                c = Course(user_id=user.id, code=code, name=item["course_name"])
                db.add(c)
                db.flush()
                courses_by_code[code] = c.id

            doc = Document(user_id=user.id, course_id=courses_by_code[code], title=item["title"])
            db.add(doc)
            db.flush()
            slug_to_doc_id[item["slug"]] = doc.id
            doc_id_to_slug[doc.id] = item["slug"]

            pdf_bytes = Path(item["path"]).read_bytes()
            ver_id = uuid.uuid4()
            rel_path, sha, size = storage.save_pdf(user.id, doc.id, ver_id, pdf_bytes)
            ver = DocumentVersion(
                id=ver_id,
                document_id=doc.id,
                version_number=1,
                original_filename=Path(item["path"]).name,
                storage_path=rel_path,
                sha256=sha,
                byte_size=size,
            )
            db.add(ver)
            db.flush()

            gen = IndexGeneration(document_id=doc.id, document_version_id=ver.id, generation_number=1)
            db.add(gen)
            db.flush()
            enqueue_index_job(db, doc.id, gen.id)

        db.commit()

    registry = get_model_registry()
    jobs_run = 0
    while run_one_job(worker_id="eval-worker", storage=storage, registry=registry):
        jobs_run += 1

    ingest_seconds = round(time.perf_counter() - t0, 2)

    with SessionLocal() as db:
        chunk_count = len(
            db.scalars(
                select(Chunk.id)
                .join(Document, Document.id == Chunk.document_id)
                .where(Document.user_id == user_id)
            ).all()
        )
        total_bytes = sum(
            db.scalars(
                select(DocumentVersion.byte_size)
                .join(Document, Document.id == DocumentVersion.document_id)
                .where(Document.user_id == user_id)
            ).all()
        )

    return user_id, slug_to_doc_id, doc_id_to_slug, {
        "documents": len(docs_meta),
        "jobs_processed": jobs_run,
        "chunks": chunk_count,
        "pdf_bytes": total_bytes,
        "ingest_seconds": ingest_seconds,
    }


def eval_mode(db, user_id, queries, doc_id_to_slug, mode_label: str):
    hits = 0
    mrr_sum = 0.0
    answerable = 0
    unanswerable_total = 0
    unanswerable_flagged_weak = 0

    cat_stats = defaultdict(lambda: {"n": 0, "hits": 0, "mrr": 0.0})
    latencies = defaultdict(list)
    failures = []

    for q in queries:
        expected = {(e["doc"], e["page_number"]) for e in q["expected"]}
        if mode_label == "hybrid_no_rerank":
            req = SearchRequest(query=q["query"], mode="smart", limit=5, include_debug=True)
            resp = execute_search(db, user_id, req, bypass_cache=True, skip_rerank=True)
        elif mode_label == "hybrid_rerank":
            req = SearchRequest(query=q["query"], mode="smart", limit=5, include_debug=True)
            resp = execute_search(db, user_id, req, bypass_cache=True, skip_rerank=False)
        else:
            req = SearchRequest(query=q["query"], mode=mode_label, limit=5, include_debug=True)
            resp = execute_search(db, user_id, req, bypass_cache=True, skip_rerank=False)

        if resp.timings_ms:
            for k, v in resp.timings_ms.model_dump().items():
                latencies[k].append(float(v))

        returned = [(doc_id_to_slug.get(r.document_id, "?"), r.page_number) for r in resp.results]

        if not expected:
            unanswerable_total += 1
            if not resp.results or all(r.relevance_label == "potentially_related" for r in resp.results):
                unanswerable_flagged_weak += 1
            continue

        answerable += 1
        cat = q["category"]
        cat_stats[cat]["n"] += 1
        rr = 0.0
        for rank, pair in enumerate(returned[:5], start=1):
            if pair in expected:
                rr = 1.0 / rank
                break
        if rr > 0:
            hits += 1
            cat_stats[cat]["hits"] += 1
        else:
            failures.append({"id": q["id"], "query": q["query"], "expected": list(expected), "got": returned[:3]})
        mrr_sum += rr
        cat_stats[cat]["mrr"] += rr

    return {
        "answerable": answerable,
        "hit_at_5": round(hits / answerable, 4) if answerable else 0.0,
        "mrr_at_5": round(mrr_sum / answerable, 4) if answerable else 0.0,
        "unanswerable_total": unanswerable_total,
        "unanswerable_flagged_weak": unanswerable_flagged_weak,
        "by_category": {
            c: {
                "n": d["n"],
                "hit_at_5": round(d["hits"] / d["n"], 4) if d["n"] else 0.0,
                "mrr_at_5": round(d["mrr"] / d["n"], 4) if d["n"] else 0.0,
            }
            for c, d in sorted(cat_stats.items())
        },
        "latencies_ms": {
            stage: {"p50": percentile(vals, 50), "p95": percentile(vals, 95)}
            for stage, vals in latencies.items()
            if any(v > 0 for v in vals)
        },
        "failures": failures,
    }


def main():
    settings = get_settings()
    storage = PrivatePDFStorage()
    queries = json.loads((ROOT / "eval" / "queries.json").read_text())

    # Measure cold model load time
    registry = get_model_registry()
    t_cold = time.perf_counter()
    registry.load_embedder()
    registry.load_reranker()
    cold_model_load_ms = round((time.perf_counter() - t_cold) * 1000.0, 2)

    user_id, _s2d, doc_id_to_slug, corpus_stats = ingest_demo_corpus(storage)

    dev_queries = [q for q in queries if q["split"] == "dev"]
    held_queries = [q for q in queries if q["split"] == "held_out"]
    modes = ["lexical_only", "semantic_only", "hybrid_no_rerank", "hybrid_rerank"]

    results = {"dev": {}, "held_out": {}}
    with SessionLocal() as db:
        for split_name, qset in (("dev", dev_queries), ("held_out", held_queries)):
            for m in modes:
                results[split_name][m] = eval_mode(db, user_id, qset, doc_id_to_slug, m)

    # Render markdown report
    lines = [
        "# Notra — Search Quality & Performance Evaluation Report",
        "",
        f"- **Generated:** {datetime.now(timezone.utc).isoformat()}",
        f"- **Hardware:** {platform.machine()} / {platform.system()} ({platform.processor() or 'CPU'})",
        f"- **Embedding model:** `{settings.embedding_model}` (revision: `{registry.embedding_status().revision}`)",
        f"- **Reranker model:** `{settings.reranker_model}` (revision: `{registry.reranker_status().revision}`)",
        f"- **Cold model load:** {cold_model_load_ms} ms",
        f"- **Pipeline config:** `rrf_k={settings.rrf_k}`, `lexical_max={settings.lexical_max_candidates}`, "
        f"`semantic_max={settings.semantic_max_candidates}`, `fusion_top_k={settings.fusion_top_k}`, "
        f"`max_chunks_per_page={settings.fusion_max_chunks_per_page}`, `chunk_target={settings.chunk_target_tokens}`, "
        f"`chunk_overlap={settings.chunk_overlap_tokens}`",
        f"- **Corpus:** {corpus_stats['documents']} PDFs, {corpus_stats['chunks']} chunks, "
        f"{corpus_stats['pdf_bytes']} bytes, ingested in {corpus_stats['ingest_seconds']} s",
        "",
    ]

    for split_name in ("dev", "held_out"):
        lines.append(f"## {split_name.replace('_', ' ').title()} Split")
        lines.append("")
        lines.append("| Mode | Answerable | Hit@5 | MRR@5 | Unanswerable Weak/Empty | Total p50 (ms) | Total p95 (ms) |")
        lines.append("|---|---:|---:|---:|---:|---:|---:|")
        for m in modes:
            r = results[split_name][m]
            tot = r["latencies_ms"].get("total_ms", {"p50": 0.0, "p95": 0.0})
            lines.append(
                f"| `{m}` | {r['answerable']} | {r['hit_at_5']:.3f} | {r['mrr_at_5']:.3f} | "
                f"{r['unanswerable_flagged_weak']}/{r['unanswerable_total']} | {tot['p50']} | {tot['p95']} |"
            )
        lines.append("")

        # Category breakdown for held_out hybrid vs lexical/semantic
        if split_name == "held_out":
            lines.append("### Held-Out Breakdown by Query Category (Hit@5 / MRR@5)")
            lines.append("")
            cats = sorted(results["held_out"]["hybrid_rerank"]["by_category"].keys())
            lines.append("| Category | n | Lexical | Semantic | Hybrid (no rerank) | Hybrid + Rerank |")
            lines.append("|---|---:|---:|---:|---:|---:|")
            for c in cats:
                n = results["held_out"]["hybrid_rerank"]["by_category"][c]["n"]
                vals = [
                    f"{results['held_out'][m]['by_category'][c]['hit_at_5']:.2f} / "
                    f"{results['held_out'][m]['by_category'][c]['mrr_at_5']:.2f}"
                    for m in modes
                ]
                lines.append(f"| `{c}` | {n} | " + " | ".join(vals) + " |")
            lines.append("")

            lines.append("### Held-Out Stage Latencies for Hybrid + Rerank (ms)")
            lines.append("")
            lines.append("| Stage | p50 (ms) | p95 (ms) |")
            lines.append("|---|---:|---:|")
            for stage, stats in results["held_out"]["hybrid_rerank"]["latencies_ms"].items():
                lines.append(f"| `{stage}` | {stats['p50']} | {stats['p95']} |")
            lines.append("")

            fails = results["held_out"]["hybrid_rerank"]["failures"]
            if fails:
                lines.append("### Held-Out Misses (Hybrid + Rerank)")
                for f in fails:
                    lines.append(f"- `{f['id']}` ({f['query']}): expected {f['expected']}, got {f['got']}")
                lines.append("")

    report_path = ROOT / "eval" / "EVALUATION_REPORT.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")
    print(f"Wrote evaluation report to {report_path}")


if __name__ == "__main__":
    main()

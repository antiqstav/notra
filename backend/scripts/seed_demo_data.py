"""Seed the default local student account with the 4-course demo PDF corpus."""
from pathlib import Path
import sys
import uuid

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.auth import ensure_default_user  # noqa: E402
from app.database import SessionLocal  # noqa: E402
from app.models import Course, Document, DocumentVersion, IndexGeneration  # noqa: E402
from app.storage import PrivatePDFStorage  # noqa: E402
from app.worker.jobs import enqueue_index_job, run_one_job  # noqa: E402
from scripts.generate_demo_corpus import generate_corpus  # noqa: E402


def main() -> None:
    corpus_dir = ROOT / "data" / "demo_corpus"
    items = generate_corpus(corpus_dir)
    storage = PrivatePDFStorage()

    with SessionLocal() as db:
        user = ensure_default_user(db)
        existing_titles = set(
            db.scalars(
                select(Document.title).where(Document.user_id == user.id, Document.deleted_at.is_(None))
            ).all()
        )
        added = 0
        for item in items:
            if item["title"] in existing_titles:
                continue
            course = db.scalar(
                select(Course).where(Course.user_id == user.id, Course.code == item["course_code"])
            )
            if course is None:
                course = Course(user_id=user.id, code=item["course_code"], name=item["course_name"])
                db.add(course)
                db.flush()

            doc = Document(user_id=user.id, course_id=course.id, title=item["title"])
            db.add(doc)
            db.flush()

            ver_id = uuid.uuid4()
            pdf_bytes = Path(item["path"]).read_bytes()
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
            added += 1

        db.commit()

    processed = 0
    while run_one_job(worker_id="seed-worker", storage=storage):
        processed += 1

    print(f"Seeded {added} new demo documents and processed {processed} indexing jobs.")


if __name__ == "__main__":
    main()

import logging
import signal
import sys
import time

from app.config import get_settings
from app.ml.models import ModelUnavailableError, get_model_registry
from app.worker.jobs import default_worker_id, run_one_job

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
)
logger = logging.getLogger("notra.worker.runner")

_running = True


def _handle_stop(signum, _frame):
    global _running
    logger.info("Received signal %s; shutting down worker cleanly...", signum)
    _running = False


def main() -> None:
    signal.signal(signal.SIGINT, _handle_stop)
    signal.signal(signal.SIGTERM, _handle_stop)

    settings = get_settings()
    worker_id = default_worker_id()
    registry = get_model_registry()

    logger.info("Starting Notra worker %s", worker_id)
    try:
        registry.load_embedder()
        logger.info("Loaded embedding model: %s", registry.embedding_status().to_dict())
    except ModelUnavailableError as exc:
        logger.warning("Embedding model unavailable at startup: %s", exc)

    while _running:
        try:
            did_work = run_one_job(worker_id=worker_id, registry=registry)
            if not did_work:
                time.sleep(settings.worker_poll_interval_seconds)
        except Exception:
            logger.exception("Unexpected error in worker loop; sleeping before retry")
            time.sleep(max(1.0, settings.worker_poll_interval_seconds))

    logger.info("Worker %s stopped.", worker_id)
    sys.exit(0)


if __name__ == "__main__":
    main()

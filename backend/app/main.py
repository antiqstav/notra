from contextlib import asynccontextmanager
import logging
import os
from pathlib import Path

from fastapi import Depends, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.api.courses import auth_router, router as courses_router
from app.api.documents import router as documents_router
from app.api.exams import router as exams_router
from app.api.search import router as search_router
from app.api.settings_ai import router as ai_settings_router
from app.config import get_settings
from app.database import get_db
from app.ml.models import ModelUnavailableError, get_model_registry
from app.schemas import HealthResponse

logger = logging.getLogger("notra.api")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_settings()
    if settings.preload_models_on_startup:
        reg = get_model_registry()
        for loader in (reg.load_embedder, reg.load_reranker):
            try:
                loader()
            except ModelUnavailableError as exc:
                logger.warning("Startup model load warning: %s", exc)
    yield


def create_app() -> FastAPI:
    settings = get_settings()
    app = FastAPI(title="Notra — Student Notes Search API", version="1.0.0", lifespan=lifespan)

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origin_list,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    app.include_router(auth_router)
    app.include_router(courses_router)
    app.include_router(documents_router)
    app.include_router(exams_router)
    app.include_router(search_router)
    app.include_router(ai_settings_router)

    @app.get("/health", response_model=HealthResponse, tags=["health"])
    def health(db: Session = Depends(get_db)):
        db_status = "ok"
        try:
            db.execute(text("SELECT 1"))
        except Exception as exc:
            db_status = f"error: {exc}"

        reg = get_model_registry()
        return HealthResponse(
            status="ok" if db_status == "ok" else "degraded",
            database=db_status,
            embedding_model=reg.embedding_status().to_dict(),
            reranker_model=reg.reranker_status().to_dict(),
        )

    # Serve built frontend SPA for the Electron desktop app & single-port local run
    env_dist = os.environ.get("NOTRA_FRONTEND_DIST")
    frontend_dist = (
        Path(env_dist).resolve()
        if env_dist
        else Path(__file__).resolve().parents[2] / "frontend" / "dist"
    )
    if frontend_dist.is_dir():
        assets_dir = frontend_dist / "assets"
        if assets_dir.is_dir():
            app.mount("/assets", StaticFiles(directory=assets_dir), name="assets")

        @app.get("/", include_in_schema=False)
        def serve_spa_root():
            return FileResponse(frontend_dist / "index.html")

    return app


app = create_app()

from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), env_file_encoding="utf-8", extra="ignore")

    app_name: str = "Notra"
    database_url: str = "postgresql+psycopg://notra:notra@localhost:5432/notra"
    storage_root: str = "./data/pdfs"

    # Model settings (CPU by default)
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_revision: str = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
    embedding_dimension: int = 384
    bge_query_instruction: str = "Represent this sentence for searching relevant passages: "
    embedding_max_tokens: int = 512

    reranker_model: str = "cross-encoder/ms-marco-MiniLM-L6-v2"
    reranker_revision: str = "233902d25c440f23af6f7d6e94d2946bac0bee0a"
    reranker_max_tokens: int = 512

    # Local Ollama Tutor LLM (Qwen3-4B custom Modelfile)
    ollama_base_url: str = "http://127.0.0.1:11434"
    ollama_model: str = "notra-tutor"

    model_device: str = "cpu"
    max_inference_concurrency: int = 2
    preload_models_on_startup: bool = False
    embedding_batch_size: int = 16
    reranker_batch_size: int = 16

    # Chunking settings (initial configurable values)
    chunk_target_tokens: int = 300
    chunk_overlap_tokens: int = 40
    chunk_max_tokens: int = 420  # Leaves room for heading prefix + special tokens inside 512

    # Retrieval pipeline settings (explicit & configurable)
    retrieval_version: str = "v1.0"
    lexical_candidates_per_config: int = 40
    lexical_max_candidates: int = 40
    semantic_max_candidates: int = 40
    rrf_k: int = 60
    fusion_top_k: int = 30
    fusion_max_chunks_per_page: int = 2
    final_max_pages: int = 5
    max_query_tokens: int = 160
    low_relevance_rerank_threshold: float = -2.0  # Calibrated in Stage 5 evaluation

    # Worker settings
    worker_poll_interval_seconds: float = 1.0
    job_lease_seconds: int = 120
    job_max_attempts: int = 3

    # Cache settings
    query_cache_max_entries: int = 256

    # Auth
    auth_secret: str = "notra-local-dev-secret"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    @property
    def storage_path(self) -> Path:
        return Path(self.storage_root).resolve()

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()

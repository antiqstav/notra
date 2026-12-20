from dataclasses import dataclass
import re
import threading
from typing import Sequence

import numpy as np

from app.chunking import FallbackWhitespaceTokenizer, HFTokenCounter, TokenCounter
from app.config import get_settings


class ModelUnavailableError(RuntimeError):
    """Raised when a local AI model cannot be loaded or invoked."""


class QueryTooLongError(ValueError):
    """Raised when a user query exceeds the configured token budget."""


@dataclass
class ModelStatus:
    name: str
    revision: str | None
    device: str
    loaded: bool
    error: str | None = None
    dimension: int | None = None
    max_tokens: int = 512

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "revision": self.revision,
            "device": self.device,
            "loaded": self.loaded,
            "error": self.error,
            "dimension": self.dimension,
            "max_tokens": self.max_tokens,
        }


class LocalModelRegistry:
    """
    Loads BAAI/bge-small-en-v1.5 and cross-encoder/ms-marco-MiniLM-L6-v2
    once per process on CPU with bounded inference concurrency.
    """

    def __init__(self):
        self._settings = get_settings()
        self._embed_lock = threading.Lock()
        self._rerank_lock = threading.Lock()
        self._semaphore = threading.Semaphore(self._settings.max_inference_concurrency)
        self._embedder = None
        self._reranker = None
        self._embed_error: str | None = None
        self._rerank_error: str | None = None
        self._embed_revision: str | None = self._settings.embedding_revision or None
        self._rerank_revision: str | None = self._settings.reranker_revision or None

    def _resolve_revision(self, model_obj) -> str | None:
        try:
            # SentenceTransformer / CrossEncoder store config/tokenizer metadata
            tok = getattr(model_obj, "tokenizer", None)
            if tok is not None:
                name_or_path = getattr(tok, "name_or_path", "")
                if "/snapshots/" in str(name_or_path):
                    return str(name_or_path).split("/snapshots/")[1].split("/")[0]
        except Exception:
            pass
        return None

    def load_embedder(self):
        if self._embedder is not None:
            return self._embedder
        with self._embed_lock:
            if self._embedder is not None:
                return self._embedder
            try:
                from sentence_transformers import SentenceTransformer

                kwargs = {"device": self._settings.model_device}
                if self._settings.embedding_revision:
                    kwargs["revision"] = self._settings.embedding_revision
                model = SentenceTransformer(self._settings.embedding_model, **kwargs)
                model.max_seq_length = self._settings.embedding_max_tokens
                self._embedder = model
                self._embed_revision = self._embed_revision or self._resolve_revision(model)
                self._embed_error = None
                return self._embedder
            except Exception as exc:
                self._embed_error = str(exc)
                raise ModelUnavailableError(f"Embedding model unavailable: {exc}") from exc

    def load_reranker(self):
        if self._reranker is not None:
            return self._reranker
        with self._rerank_lock:
            if self._reranker is not None:
                return self._reranker
            try:
                from sentence_transformers import CrossEncoder

                kwargs = {
                    "device": self._settings.model_device,
                    "max_length": self._settings.reranker_max_tokens,
                }
                if self._settings.reranker_revision:
                    kwargs["revision"] = self._settings.reranker_revision
                model = CrossEncoder(self._settings.reranker_model, **kwargs)
                self._reranker = model
                self._rerank_revision = self._rerank_revision or self._resolve_revision(model)
                self._rerank_error = None
                return self._reranker
            except Exception as exc:
                self._rerank_error = str(exc)
                raise ModelUnavailableError(f"Reranker model unavailable: {exc}") from exc

    def get_embedding_tokenizer(self) -> TokenCounter:
        try:
            model = self.load_embedder()
            if getattr(model, "tokenizer", None) is not None:
                return HFTokenCounter(model.tokenizer)
        except ModelUnavailableError:
            pass
        return FallbackWhitespaceTokenizer()

    def validate_query_length(self, query: str) -> int:
        tok = self.get_embedding_tokenizer()
        q_tokens = tok.count_tokens(query)
        if q_tokens > self._settings.max_query_tokens:
            raise QueryTooLongError(
                f"Query is too long ({q_tokens} tokens; maximum is {self._settings.max_query_tokens}). "
                "Please shorten your query so final constraints are not truncated."
            )
        return q_tokens

    def embed_passages(self, passages: Sequence[str]) -> list[list[float]]:
        """Embed document passages WITHOUT the BGE query instruction, L2-normalized."""
        if not passages:
            return []
        model = self.load_embedder()
        with self._semaphore:
            vectors = model.encode(
                list(passages),
                batch_size=self._settings.embedding_batch_size,
                normalize_embeddings=True,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
        return np.asarray(vectors, dtype=np.float32).tolist()

    def embed_query(self, query: str) -> list[float]:
        """Embed a search query WITH the documented BGE retrieval instruction, L2-normalized."""
        self.validate_query_length(query)
        model = self.load_embedder()
        prefixed = f"{self._settings.bge_query_instruction}{query}"
        with self._semaphore:
            vec = model.encode(
                prefixed,
                normalize_embeddings=True,
                show_progress_bar=False,
                convert_to_numpy=True,
            )
        return np.asarray(vec, dtype=np.float32).tolist()

    def fit_passage_to_reranker_budget(self, query: str, passage: str) -> tuple[str, bool]:
        """
        Ensure (query, passage) fits within reranker_max_tokens (512).
        If the passage exceeds the remaining budget, select a match-centered window
        around the highest query-term overlap so matching text is not silently truncated.
        Returns (fitted_passage, was_windowed).
        """
        model = self.load_reranker()
        tok = model.tokenizer
        q_ids = tok.encode(query, add_special_tokens=False)
        # Reserve 3 special tokens: [CLS] query [SEP] passage [SEP]
        remaining = max(32, self._settings.reranker_max_tokens - len(q_ids) - 3)
        p_ids = tok.encode(passage, add_special_tokens=False)
        if len(p_ids) <= remaining:
            return passage, False

        # Find best character window centered on query term occurrences
        q_terms = {t.lower() for t in re.findall(r"[A-Za-z0-9_]+", query) if len(t) >= 2}
        words = list(re.finditer(r"\S+", passage))
        if not words:
            truncated = tok.decode(p_ids[:remaining], skip_special_tokens=True)
            return truncated, True

        best_idx = 0
        best_hits = -1
        window_words = max(20, int(remaining * 0.72))
        for start_i in range(0, len(words), max(1, window_words // 4)):
            end_i = min(len(words), start_i + window_words)
            snippet = passage[words[start_i].start() : words[end_i - 1].end()].lower()
            hits = sum(1 for t in q_terms if t in snippet)
            if hits > best_hits:
                best_hits = hits
                best_idx = start_i

        # Expand/trim around best_idx to fit exact token budget
        start_char = words[best_idx].start()
        end_word = min(len(words), best_idx + window_words)
        candidate = passage[start_char : words[end_word - 1].end()]
        cand_ids = tok.encode(candidate, add_special_tokens=False)
        while len(cand_ids) > remaining and end_word > best_idx + 1:
            end_word -= 1
            candidate = passage[start_char : words[end_word - 1].end()]
            cand_ids = tok.encode(candidate, add_special_tokens=False)
        if len(cand_ids) > remaining:
            candidate = tok.decode(cand_ids[:remaining], skip_special_tokens=True)
        return candidate, True

    def rerank(self, query: str, passages: Sequence[str]) -> tuple[list[float], int]:
        """
        Score (query, passage) pairs with cross-encoder/ms-marco-MiniLM-L6-v2.
        Returns (scores, windowed_count).
        """
        if not passages:
            return [], 0
        model = self.load_reranker()
        pairs: list[tuple[str, str]] = []
        windowed_count = 0
        for p in passages:
            fitted, was_windowed = self.fit_passage_to_reranker_budget(query, p)
            if was_windowed:
                windowed_count += 1
            pairs.append((query, fitted))

        with self._semaphore:
            scores = model.predict(
                pairs,
                batch_size=self._settings.reranker_batch_size,
                show_progress_bar=False,
            )
        return [float(s) for s in scores], windowed_count

    def embedding_status(self) -> ModelStatus:
        return ModelStatus(
            name=self._settings.embedding_model,
            revision=self._embed_revision,
            device=self._settings.model_device,
            loaded=self._embedder is not None,
            error=self._embed_error,
            dimension=self._settings.embedding_dimension,
            max_tokens=self._settings.embedding_max_tokens,
        )

    def reranker_status(self) -> ModelStatus:
        return ModelStatus(
            name=self._settings.reranker_model,
            revision=self._rerank_revision,
            device=self._settings.model_device,
            loaded=self._reranker is not None,
            error=self._rerank_error,
            dimension=None,
            max_tokens=self._settings.reranker_max_tokens,
        )

    def index_config_snapshot(self) -> dict:
        return {
            "extraction": "pymupdf-dict-blocks-v1",
            "normalization": "lowercase-collapse-ws-preserve-punct-v1",
            "chunk_target_tokens": self._settings.chunk_target_tokens,
            "chunk_overlap_tokens": self._settings.chunk_overlap_tokens,
            "embedding_model": self._settings.embedding_model,
            "embedding_revision": self._embed_revision,
            "embedding_dimension": self._settings.embedding_dimension,
            "bge_query_instruction": self._settings.bge_query_instruction,
            "reranker_model": self._settings.reranker_model,
            "reranker_revision": self._rerank_revision,
        }


_registry: LocalModelRegistry | None = None
_registry_lock = threading.Lock()


def get_model_registry() -> LocalModelRegistry:
    global _registry
    if _registry is None:
        with _registry_lock:
            if _registry is None:
                _registry = LocalModelRegistry()
    return _registry

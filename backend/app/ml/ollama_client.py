"""Local Ollama client with model switching, live token streaming, and vision support."""
from __future__ import annotations

from collections.abc import Iterator
import json
import logging
from pathlib import Path
import re
from typing import Any

import httpx

from app.config import get_settings

logger = logging.getLogger("notra.ollama")

_THINK_TAG_RE = re.compile(r"<think>.*?</think>\s*", re.DOTALL)

NOTRA_TUTOR_SYSTEM_PROMPT = (
    "You are Notra, a concise college exam tutor grounded in the student's lecture notes.\n"
    "- Never write greetings, filler, meta-commentary, or internal monologue. Start immediately with the answer.\n"
    "- NEVER output raw LaTeX delimiters or commands like \\(, \\), \\[, \\], $, \\frac, or \\rightarrow. "
    "Write every formula cleanly inline on the same line using plain text and Unicode (e.g., x → a, f(x), (f(x+h)-f(x))/h, d/dx, x^2, ≤, ≥, ≠, ∞, ∫, √(x)). "
    "Never split fractions across lines or leave blank spaces where an expression belongs.\n"
    "- When full lecture note pages are provided, follow the professor's exact definitions, notation, theorem names, "
    "and proof steps, citing [Document, p. X].\n"
    "- When a VERIFIED SYMBOLIC COMPUTATION is provided, treat its exact mathematical result and equivalence check as "
    "ground truth—never contradict it; explain the steps clearly in the professor's notation.\n"
    "- If page images are attached, inspect any diagrams, graphs, plots, circuits, or handwritten equations directly.\n"
    "- If the notes do not cover a detail, still answer clearly using standard terminology and briefly note that it was not in the uploaded notes.\n"
    "- When evaluating a student's attempt, start with Correct, Partially Correct, or Incorrect, then pinpoint concisely "
    "why their reasoning works or the exact step where it breaks."
)

RECOMMENDED_MODELS: list[dict[str, Any]] = [
    {
        "id": "notra-tutor",
        "label": "Notra Tutor (Qwen2.5 3B)",
        "size_label": "~1.9 GB",
        "description": "Fast everyday tutor tuned for 8 GB MacBooks.",
        "vision": False,
    },
    {
        "id": "phi4-mini",
        "label": "Phi-4 Mini (3.8B)",
        "size_label": "~2.5 GB",
        "description": "Sharper STEM, math, logic, and CS reasoning.",
        "vision": False,
    },
    {
        "id": "gemma3:4b",
        "label": "Gemma 3 (4B Vision)",
        "size_label": "~3.3 GB",
        "description": "Sees diagrams, graphs, and handwritten equations directly on your PDF pages.",
        "vision": True,
    },
]


class OllamaUnavailableError(RuntimeError):
    """Raised when local Ollama is not running or the configured model is missing."""


def _ai_settings_path() -> Path:
    return get_settings().storage_path.parent / "ai_settings.json"


def get_active_ollama_model() -> str:
    cfg_path = _ai_settings_path()
    if cfg_path.is_file():
        try:
            data = json.loads(cfg_path.read_text(encoding="utf-8"))
            chosen = str(data.get("model") or "").strip()
            if chosen:
                return chosen
        except Exception:
            pass
    return get_settings().ollama_model


def set_active_ollama_model(model: str) -> str:
    cleaned = model.strip()
    if not cleaned:
        raise ValueError("Model name cannot be empty.")
    cfg_path = _ai_settings_path()
    cfg_path.parent.mkdir(parents=True, exist_ok=True)
    cfg_path.write_text(json.dumps({"model": cleaned}, indent=2), encoding="utf-8")
    return cleaned


def is_vision_model(model_name: str) -> bool:
    low = (model_name or "").strip().lower()
    if not low:
        return False
    # gemma3:1b is text-only; gemma3:4b/12b/27b and vl/vision/llava/minicpm-v support images
    if low.startswith("gemma3") and ":1b" not in low:
        return True
    return any(tag in low for tag in ("vl", "vision", "llava", "minicpm-v", "pixtral", "moondream"))


def _model_matches(installed_name: str, target: str) -> bool:
    a = installed_name.strip().lower()
    b = target.strip().lower()
    if a == b:
        return True
    if ":" not in b and a == f"{b}:latest":
        return True
    if ":" not in a and b == f"{a}:latest":
        return True
    return False


def _strip_think_tags(text: str) -> str:
    return _THINK_TAG_RE.sub("", text).strip()


def check_ollama_status() -> dict[str, Any]:
    settings = get_settings()
    base = settings.ollama_base_url.rstrip("/")
    active = get_active_ollama_model()
    try:
        r = httpx.get(f"{base}/api/tags", timeout=2.5)
        if r.status_code == 200:
            raw_models = [m.get("name", "") for m in r.json().get("models", []) if m.get("name")]
            ready = any(_model_matches(m, active) for m in raw_models)
            recs = []
            for rec in RECOMMENDED_MODELS:
                recs.append(
                    {
                        **rec,
                        "installed": any(_model_matches(m, rec["id"]) for m in raw_models),
                    }
                )
            return {
                "running": True,
                "active_model": active,
                "model": active,
                "model_ready": ready,
                "is_vision": is_vision_model(active),
                "recommended_models": recs,
                "installed_models": raw_models,
            }
    except Exception as exc:
        recs = [{**rec, "installed": False} for rec in RECOMMENDED_MODELS]
        return {
            "running": False,
            "active_model": active,
            "model": active,
            "model_ready": False,
            "is_vision": is_vision_model(active),
            "recommended_models": recs,
            "installed_models": [],
            "error": str(exc),
        }
    recs = [{**rec, "installed": False} for rec in RECOMMENDED_MODELS]
    return {
        "running": False,
        "active_model": active,
        "model": active,
        "model_ready": False,
        "is_vision": is_vision_model(active),
        "recommended_models": recs,
        "installed_models": [],
    }


def _resolve_system_prompt(model: str, system_override: str | None) -> str | None:
    if system_override:
        return system_override
    # `notra-tutor` already bakes the prompt into its Modelfile, but injecting the
    # canonical prompt for other models (phi4-mini, gemma3:4b, etc.) keeps behavior uniform.
    if model.strip().lower() not in ("notra-tutor", "notra-tutor:latest"):
        return NOTRA_TUTOR_SYSTEM_PROMPT
    return None


def generate_tutor_text(
    prompt: str,
    system_override: str | None = None,
    think: bool = False,
    max_tokens: int = 1600,
    timeout_seconds: float = 180.0,
    images: list[str] | None = None,
    model_override: str | None = None,
) -> str:
    """Non-streaming local Ollama chat call (used for study guides, mock exams, and non-stream Q&A)."""
    settings = get_settings()
    base = settings.ollama_base_url.rstrip("/")
    model = model_override or get_active_ollama_model()

    messages: list[dict[str, Any]] = []
    sys_msg = _resolve_system_prompt(model, system_override)
    if sys_msg:
        messages.append({"role": "system", "content": sys_msg})

    user_msg: dict[str, Any] = {"role": "user", "content": prompt}
    if images and is_vision_model(model):
        user_msg["images"] = images
    messages.append(user_msg)

    total_chars = len(prompt)
    ctx_size = 6144 if total_chars > 10500 else 4096

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "keep_alive": "15m",
        "options": {
            "temperature": 0.12,
            "num_predict": max_tokens,
            "num_ctx": ctx_size,
        },
    }

    try:
        resp = httpx.post(f"{base}/api/chat", json=payload, timeout=timeout_seconds)
    except Exception as exc:
        raise OllamaUnavailableError(
            f"Local Ollama server is not reachable at {base}. Start it with `ollama serve`."
        ) from exc

    if resp.status_code != 200:
        raise OllamaUnavailableError(f"Ollama returned HTTP {resp.status_code}: {resp.text[:300]}")

    data = resp.json()
    raw = (data.get("message") or {}).get("content", "")
    return _strip_think_tags(raw)


def stream_tutor_chat(
    messages: list[dict[str, Any]],
    system_override: str | None = None,
    max_tokens: int = 1400,
    timeout_seconds: float = 180.0,
    model_override: str | None = None,
) -> Iterator[str]:
    """Stream text tokens live from local Ollama `/api/chat`."""
    settings = get_settings()
    base = settings.ollama_base_url.rstrip("/")
    model = model_override or get_active_ollama_model()

    final_messages: list[dict[str, Any]] = []
    sys_msg = _resolve_system_prompt(model, system_override)
    if sys_msg:
        final_messages.append({"role": "system", "content": sys_msg})
    final_messages.extend(messages)

    total_chars = sum(len(str(m.get("content") or "")) for m in final_messages)
    ctx_size = 6144 if total_chars > 10500 else 4096

    payload = {
        "model": model,
        "messages": final_messages,
        "stream": True,
        "keep_alive": "15m",
        "options": {
            "temperature": 0.12,
            "num_predict": max_tokens,
            "num_ctx": ctx_size,
        },
    }

    in_think = False
    try:
        with httpx.stream("POST", f"{base}/api/chat", json=payload, timeout=timeout_seconds) as resp:
            if resp.status_code != 200:
                body = resp.read().decode("utf-8", errors="replace")[:300]
                raise OllamaUnavailableError(f"Ollama returned HTTP {resp.status_code}: {body}")

            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    chunk = json.loads(line)
                except json.JSONDecodeError:
                    continue
                token = (chunk.get("message") or {}).get("content", "")
                if not token:
                    if chunk.get("done"):
                        break
                    continue

                # Strip any <think>...</think> monologue cleanly during streaming
                if "<think>" in token:
                    in_think = True
                    before = token.split("<think>", 1)[0]
                    if before:
                        yield before
                    if "</think>" in token:
                        in_think = False
                        after = token.split("</think>", 1)[1]
                        if after:
                            yield after
                    continue
                if in_think:
                    if "</think>" in token:
                        in_think = False
                        after = token.split("</think>", 1)[1].lstrip()
                        if after:
                            yield after
                    continue

                yield token
                if chunk.get("done"):
                    break
    except OllamaUnavailableError:
        raise
    except Exception as exc:
        raise OllamaUnavailableError(
            f"Local Ollama server is not reachable at {base}. Start it with `ollama serve`."
        ) from exc


def stream_pull_model(model: str) -> Iterator[dict[str, Any]]:
    """Stream Ollama model pull progress dictionaries."""
    settings = get_settings()
    base = settings.ollama_base_url.rstrip("/")
    try:
        with httpx.stream(
            "POST",
            f"{base}/api/pull",
            json={"name": model, "stream": True},
            timeout=httpx.Timeout(connect=10.0, read=600.0, write=30.0, pool=10.0),
        ) as resp:
            if resp.status_code != 200:
                body = resp.read().decode("utf-8", errors="replace")[:300]
                raise OllamaUnavailableError(f"Ollama pull failed ({resp.status_code}): {body}")
            for line in resp.iter_lines():
                if not line:
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if data.get("error"):
                    raise OllamaUnavailableError(str(data["error"]))
                total = int(data.get("total") or 0)
                completed = int(data.get("completed") or 0)
                pct = int(round((completed / total) * 100)) if total > 0 else None
                yield {
                    "status": str(data.get("status") or "downloading"),
                    "completed": completed,
                    "total": total,
                    "percent": pct,
                }
    except OllamaUnavailableError:
        raise
    except Exception as exc:
        raise OllamaUnavailableError(f"Could not pull model '{model}': {exc}") from exc

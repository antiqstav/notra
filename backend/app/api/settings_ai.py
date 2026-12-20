import json
import re

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field

from app.auth import get_current_user
from app.ml.ollama_client import (
    OllamaUnavailableError,
    check_ollama_status,
    set_active_ollama_model,
    stream_pull_model,
)
from app.models import User

router = APIRouter(prefix="/api/settings/ai", tags=["ai-settings"])

_VALID_MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:/-]{0,80}$")


class SelectModelRequest(BaseModel):
    model: str = Field(min_length=1, max_length=80)


@router.get("")
def get_ai_settings(_user: User = Depends(get_current_user)):
    return check_ollama_status()


@router.post("/model")
def select_ai_model(
    payload: SelectModelRequest,
    _user: User = Depends(get_current_user),
):
    model = payload.model.strip()
    if not _VALID_MODEL_RE.match(model):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid model name.")

    info = check_ollama_status()
    if not info.get("running"):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Local Ollama is not running. Start Ollama and try again.",
        )

    installed = [m.lower() for m in info.get("installed_models", [])]
    low = model.lower()
    is_present = any(
        m == low or (":" not in low and m == f"{low}:latest") or (":" not in m and low == f"{m}:latest")
        for m in installed
    )
    if not is_present:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Model '{model}' is not downloaded yet. Download it first.",
        )

    set_active_ollama_model(model)
    return check_ollama_status()


@router.post("/pull")
def pull_ai_model(
    payload: SelectModelRequest,
    _user: User = Depends(get_current_user),
):
    model = payload.model.strip()
    if not _VALID_MODEL_RE.match(model):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid model name.")

    def event_stream():
        try:
            for progress in stream_pull_model(model):
                yield json.dumps({"type": "progress", **progress}) + "\n"
            set_active_ollama_model(model)
            updated = check_ollama_status()
            yield json.dumps({"type": "done", "settings": updated}) + "\n"
        except OllamaUnavailableError as exc:
            yield json.dumps({"type": "error", "message": str(exc)}) + "\n"

    return StreamingResponse(
        event_stream(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

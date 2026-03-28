"""Moondream Vision FastAPI server (real model)."""

import io
import logging
import os
import threading
import time
from enum import Enum
from typing import Any, Optional

import torch
from fastapi import FastAPI, File, HTTPException, UploadFile
from PIL import Image
from transformers import AutoModelForCausalLM
import uvicorn


logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

app = FastAPI(
    title="Moondream Vision API",
    description="Vision analysis powered by Moondream 2B",
    version="2.0.0",
)


class ModelState:
    model = None
    device: Optional[str] = None
    dtype: Optional[str] = None
    model_id: Optional[str] = None
    revision: Optional[str] = None
    loading: bool = False
    load_error: Optional[str] = None
    load_started_at: Optional[float] = None
    load_finished_at: Optional[float] = None


state = ModelState()


class AnalysisMode(str, Enum):
    QUERY = "query"
    CAPTION = "caption"
    DETECT = "detect"


def _to_text(value: Any, key_hint: str = "") -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        if key_hint and key_hint in value and isinstance(value[key_hint], str):
            return value[key_hint]
        for key in ("answer", "caption", "text", "response"):
            if isinstance(value.get(key), str):
                return value[key]
        return str(value)
    return str(value)


def _safe_caption(image: Image.Image) -> str:
    try:
        result = state.model.caption(image, length="normal")
        return _to_text(result, "caption")
    except RuntimeError as e:
        if "Half" in str(e) or "float16" in str(e).lower():
            logger.warning("Float16 not supported on CPU, converting model to float32")
            # Force conversion to float32 if on CPU
            if state.device == "cpu":
                state.model = state.model.float()
            result = state.model.caption(image, length="normal")
            return _to_text(result, "caption")
        raise


def _safe_query(image: Image.Image, question: str) -> str:
    try:
        result = state.model.query(image, question)
        return _to_text(result, "answer")
    except RuntimeError as e:
        if "Half" in str(e) or "float16" in str(e).lower():
            logger.warning("Float16 not supported on CPU, converting model to float32")
            # Force conversion to float32 if on CPU
            if state.device == "cpu":
                state.model = state.model.float()
            result = state.model.query(image, question)
            return _to_text(result, "answer")
        raise


def _read_image(contents: bytes) -> Image.Image:
    if not contents:
        raise HTTPException(status_code=400, detail="Empty file")
    image = Image.open(io.BytesIO(contents))
    if image.mode not in ["RGB", "RGBA", "L"]:
        image = image.convert("RGB")
    return image


def _load_model_blocking() -> None:
    state.loading = True
    state.load_error = None
    state.load_started_at = time.time()
    state.load_finished_at = None

    model_id = os.getenv("MOONDREAM_MODEL_ID", "vikhyatk/moondream2")
    revision = os.getenv("MOONDREAM_REVISION", "2025-04-14")

    device = "cuda" if torch.cuda.is_available() else "cpu"
    # Always use float32 for CPU to avoid "addmm_impl_cpu_" errors
    dtype = torch.float16 if device == "cuda" else torch.float32

    try:
        logger.info(
            "Loading real Moondream model in background: model_id=%s revision=%s device=%s dtype=%s",
            model_id,
            revision,
            device,
            dtype,
        )

        state.model = AutoModelForCausalLM.from_pretrained(
            model_id,
            revision=revision,
            trust_remote_code=True,
            torch_dtype=dtype,
        )
        state.model.to(device)
        # Explicitly ensure float32 if on CPU
        if device == "cpu":
            state.model = state.model.float()
        state.model.eval()

        state.device = device
        state.dtype = str(dtype)
        state.model_id = model_id
        state.revision = revision
        state.load_finished_at = time.time()

        logger.info(
            "Moondream loaded successfully in %.1fs",
            state.load_finished_at - (state.load_started_at or state.load_finished_at),
        )
    except Exception as exc:
        err_text = str(exc)
        if "ModelWrapper" in err_text and "untagged enum" in err_text:
            err_text = (
                "Model format mismatch for selected revision. "
                "Set MOONDREAM_REVISION to an older compatible revision (e.g. 2025-04-14) "
                "or update the runtime stack."
            )

        state.load_error = err_text
        logger.error("Failed to load Moondream model: %s", exc, exc_info=True)
    finally:
        state.loading = False


@app.on_event("startup")
async def load_model() -> None:
    # Do not block server startup during first-time model download/load.
    loader = threading.Thread(target=_load_model_blocking, daemon=True)
    loader.start()
    logger.info("Moondream loader thread started")


@app.get("/health")
async def health_check() -> dict:
    elapsed = None
    if state.load_started_at:
        end = state.load_finished_at or time.time()
        elapsed = round(end - state.load_started_at, 1)

    return {
        "status": "healthy" if state.model is not None else ("error" if state.load_error else "loading"),
        "model_loaded": state.model is not None,
        "loading": state.loading,
        "load_error": state.load_error,
        "load_elapsed_seconds": elapsed,
        "model_id": state.model_id,
        "revision": state.revision,
        "device": state.device,
        "dtype": state.dtype,
    }


@app.post("/analyze-image")
async def analyze_image(
    file: UploadFile = File(...),
    mode: AnalysisMode = AnalysisMode.QUERY,
    query: Optional[str] = None,
):
    try:
        if state.model is None:
            if state.load_error:
                raise HTTPException(status_code=503, detail=f"Model load failed: {state.load_error}")
            raise HTTPException(status_code=503, detail="Model is still loading, try again shortly")

        contents = await file.read()
        image = _read_image(contents)
        logger.info("Processing image: %s (mode=%s)", file.filename, mode)

        if mode == AnalysisMode.CAPTION:
            return {
                "mode": "caption",
                "caption": _safe_caption(image),
                "tier": "moondream",
            }

        if mode == AnalysisMode.DETECT:
            detect_q = (
                "What are the main steps or components visible in this workflow diagram? "
                "List them as numbered steps."
            )
            return {
                "mode": "detect",
                "detection": _safe_query(image, detect_q),
                "tier": "moondream",
            }

        default_query = (
            "Describe this image in detail, focusing on any UI elements, workflow "
            "steps, or automation patterns visible."
        )
        final_query = query or default_query
        return {
            "mode": "query",
            "query": final_query,
            "response": _safe_query(image, final_query),
            "tier": "moondream",
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Analysis error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/analyze-workflow")
async def analyze_workflow(file: UploadFile = File(...)):
    try:
        if state.model is None:
            if state.load_error:
                raise HTTPException(status_code=503, detail=f"Model load failed: {state.load_error}")
            raise HTTPException(status_code=503, detail="Model is still loading, try again shortly")

        contents = await file.read()
        image = _read_image(contents)
        logger.info("Analyzing workflow image: %s", file.filename)

        summary = _safe_caption(image)
        workflow_steps = _safe_query(
            image,
            "List all workflow steps/nodes in this image in execution order, each on a new line.",
        )
        connections = _safe_query(
            image,
            "Describe how nodes are connected and what triggers transitions between them.",
        )
        services = _safe_query(
            image,
            "List all external services or integrations mentioned or implied.",
        )

        return {
            "mode": "workflow_analysis",
            "tier": "moondream",
            "analysis": {
                "summary": summary,
                "workflow_steps": workflow_steps,
                "connections": connections,
                "services": services,
            },
        }
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("Workflow analysis error: %s", exc, exc_info=True)
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/models")
async def list_models():
    return {
        "models": [
            {
                "id": state.model_id or "vikhyatk/moondream2",
                "name": "Moondream 2B",
                "type": "Vision Language Model",
                "capabilities": ["caption", "query", "detect"],
                "revision": state.revision,
            }
        ],
        "loaded": state.model is not None,
        "device": state.device,
        "dtype": state.dtype,
    }


if __name__ == "__main__":
    port = int(os.getenv("PORT", 8001))
    host = os.getenv("HOST", "0.0.0.0")
    logger.info("Starting Moondream Vision API on %s:%s", host, port)
    uvicorn.run(app, host=host, port=port, log_level="info")

"""
ML Engine Router — training, inference, and model management.
"""
import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from fastapi import APIRouter, Depends, Query, HTTPException, Request
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_authenticated_user_id, get_database, limiter
from app.services.ml_engine import MLEngineService
from app.services.orchestrators import PredictionOrchestrator
from app.models.predictions import TrainRequest, PredictRequest

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/api/v1/ml",
    tags=["ML Engine"],
    dependencies=[Depends(get_authenticated_user_id)],
)

ALLOWED_MODEL_TYPES = {"ensemble", "xgboost", "lightgbm", "lstm"}
ALLOWED_TIMEFRAMES = {"5m", "15m", "1h", "4h", "1d"}
SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{2,12}/[A-Z0-9]{2,12}$")


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> MLEngineService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return MLEngineService(db)


def _get_db(db: AsyncIOMotorDatabase = Depends(get_database)) -> AsyncIOMotorDatabase:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return db


def _normalize_symbol(raw_symbol: str) -> str:
    symbol = (raw_symbol or "").strip().upper()
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    if "/" not in symbol:
        symbol = f"{symbol}/USDT"
    if not SYMBOL_PATTERN.match(symbol):
        raise HTTPException(status_code=400, detail="Invalid symbol format. Expected BASE/QUOTE (e.g., HBAR/USDT)")
    return symbol


def _validate_timeframe(raw_timeframe: str) -> str:
    timeframe = (raw_timeframe or "").strip().lower()
    if timeframe not in ALLOWED_TIMEFRAMES:
        allowed = ", ".join(sorted(ALLOWED_TIMEFRAMES))
        raise HTTPException(status_code=400, detail=f"Invalid timeframe '{raw_timeframe}'. Allowed: {allowed}")
    return timeframe


def _validate_model_type(raw_model_type: str) -> str:
    model_type = (raw_model_type or "").strip().lower() or "ensemble"
    if model_type not in ALLOWED_MODEL_TYPES:
        allowed = ", ".join(sorted(ALLOWED_MODEL_TYPES))
        raise HTTPException(status_code=400, detail=f"Invalid model_type '{raw_model_type}'. Allowed: {allowed}")
    return model_type


async def _persist_live_prediction(
    *,
    svc: MLEngineService,
    symbol: str,
    timeframe: str,
    requested_model_type: str,
    result: dict,
) -> None:
    """Persist orchestrated live prediction so stored-first stays consistent with latest returned signal."""
    prediction = result.get("prediction")
    if not prediction:
        return

    prediction_doc = {
        "timestamp": datetime.now(timezone.utc),
        "symbol": symbol,
        "timeframe": timeframe,
        "prediction": prediction,
        "confidence": float(result.get("confidence", 0.0) or 0.0),
        "probabilities": result.get("probabilities") or {},
        "model_version": result.get("model_version") or "orchestrated_live",
        "model_type": requested_model_type,
        "resolved_model_type": result.get("model_type") or requested_model_type,
        "source": result.get("source") or "live",
        "reasons": result.get("reasons") or [],
        "indicators": result.get("indicators") or {},
        "consensus": result.get("consensus") or {},
        "market_regime": result.get("market_regime") or {},
        "created_at": datetime.now(timezone.utc),
    }
    await svc.predictions_repo.save_prediction(prediction_doc)


# ── Training ─────────────────────────────────────────────────

@router.post("/train")
async def train_models(
    body: TrainRequest,
    svc: MLEngineService = Depends(_service),
):
    """Train ML models on features from MongoDB."""
    return await svc.train(
        symbol=body.symbol,
        timeframe=body.timeframe,
        model_types=body.model_types,
        test_size=body.test_size,
        lookback=body.lookback,
        threshold=body.threshold,
        label_mode=body.label_mode,
        neutral_zone_threshold=body.neutral_zone_threshold,
    )


# ── Prediction ───────────────────────────────────────────────

@router.post("/predict")
@limiter.limit("10/minute")
async def predict(
    request: Request,
    body: PredictRequest,
    db: AsyncIOMotorDatabase = Depends(_get_db),
):
    """Run inference using ML models or indicator fallback."""
    started = time.perf_counter()
    symbol = _normalize_symbol(body.symbol)
    timeframe = _validate_timeframe(body.timeframe)
    model_type = _validate_model_type(body.model_type)
    logger.info(
        "predict_request_received",
        extra={"symbol": symbol, "timeframe": timeframe, "model_type": model_type},
    )

    orch = PredictionOrchestrator(db)
    try:
        result = await orch.predict(
            symbol=symbol,
            timeframe=timeframe,
            model_type=model_type,
        )
        if result.get("status") == "predicted" and result.get("prediction"):
            svc = MLEngineService(db)
            try:
                await _persist_live_prediction(
                    svc=svc,
                    symbol=symbol,
                    timeframe=timeframe,
                    requested_model_type=model_type,
                    result=result,
                )
            except Exception:
                logger.warning(
                    "predict_live_persist_failed",
                    exc_info=True,
                    extra={"symbol": symbol, "timeframe": timeframe, "model_type": model_type},
                )
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "predict_request_completed",
            extra={
                "symbol": symbol,
                "timeframe": timeframe,
                "model_type": model_type,
                "status": result.get("status"),
                "prediction": result.get("prediction"),
                "source": result.get("source"),
                "elapsed_ms": elapsed_ms,
            },
        )
        return result
    except HTTPException:
        raise
    except Exception as exc:
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.error(
            "predict_endpoint_failed",
            exc_info=True,
            extra={"symbol": symbol, "timeframe": timeframe, "model_type": model_type, "elapsed_ms": elapsed_ms},
        )
        raise HTTPException(status_code=502, detail="Prediction engine unavailable") from exc


@router.get("/predictions/{symbol:path}/latest")
async def get_latest_prediction(
    symbol: str,
    timeframe: str = Query(default="1h"),
    model_type: str | None = Query(default=None),
    db: AsyncIOMotorDatabase = Depends(_get_db),
):
    """
    Get prediction with stored-first behavior for speed.
    Returns the most recent stored prediction instantly if available,
    then only falls back to live inference when nothing is stored.
    """
    started = time.perf_counter()
    symbol_normalized = _normalize_symbol(symbol)
    timeframe_validated = _validate_timeframe(timeframe)
    model_type_validated = _validate_model_type(model_type or "ensemble")
    logger.info(
        "latest_prediction_request_received",
        extra={"symbol": symbol_normalized, "timeframe": timeframe_validated, "model_type": model_type_validated},
    )

    # ── 1. Try stored prediction first (instant, no ML overhead) ──
    svc = MLEngineService(db)
    stored = await svc.get_latest_prediction(symbol_normalized, timeframe_validated, model_type_validated)
    if stored and stored.get("prediction"):
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "latest_prediction_stored_returned",
            extra={
                "symbol": symbol_normalized,
                "timeframe": timeframe_validated,
                "model_type": model_type_validated,
                "prediction": stored.get("prediction"),
                "elapsed_ms": elapsed_ms,
            },
        )
        return stored

    # ── 2. No stored prediction: generate live (slow path) ──
    orch = PredictionOrchestrator(db)
    try:
        live_result = await asyncio.wait_for(
            orch.predict(symbol_normalized, timeframe_validated, model_type_validated),
            timeout=20.0,
        )
    except asyncio.TimeoutError:
        logger.warning(
            "latest_prediction_live_timeout",
            extra={"symbol": symbol_normalized, "timeframe": timeframe_validated},
        )
        live_result = {"status": "timeout", "message": "Prediction timed out — try again shortly"}
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "latest_prediction_live_failed",
            exc_info=True,
            extra={"symbol": symbol_normalized, "timeframe": timeframe_validated, "model_type": model_type_validated},
        )
        live_result = {"status": "error", "message": "Live prediction unavailable"}

    if live_result and live_result.get("status") == "predicted" and live_result.get("prediction"):
        try:
            await _persist_live_prediction(
                svc=svc,
                symbol=symbol_normalized,
                timeframe=timeframe_validated,
                requested_model_type=model_type_validated,
                result=live_result,
            )
        except Exception:
            logger.warning(
                "latest_prediction_live_persist_failed",
                exc_info=True,
                extra={"symbol": symbol_normalized, "timeframe": timeframe_validated, "model_type": model_type_validated},
            )

        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.info(
            "latest_prediction_live_returned",
            extra={
                "symbol": symbol_normalized,
                "timeframe": timeframe_validated,
                "model_type": model_type_validated,
                "status": live_result.get("status"),
                "prediction": live_result.get("prediction"),
                "source": live_result.get("source"),
                "elapsed_ms": elapsed_ms,
            },
        )
        return live_result

    elapsed_ms = int((time.perf_counter() - started) * 1000)
    logger.warning(
        "latest_prediction_unavailable",
        extra={
            "symbol": symbol_normalized,
            "timeframe": timeframe_validated,
            "model_type": model_type_validated,
            "live_status": (live_result or {}).get("status"),
            "elapsed_ms": elapsed_ms,
        },
    )
    return live_result


@router.get("/predictions/{symbol:path}")
async def get_predictions(
    symbol: str,
    timeframe: str = Query(default="1h"),
    model_type: str | None = Query(default=None),
    limit: int = Query(default=50, le=500),
    svc: MLEngineService = Depends(_service),
):
    """Query stored predictions."""
    return await svc.get_predictions(symbol, timeframe, model_type, limit)


@router.get("/predictions/{symbol:path}/stats")
async def get_prediction_stats(
    symbol: str,
    timeframe: str = Query(default="1h"),
    svc: MLEngineService = Depends(_service),
):
    """Get prediction label distribution."""
    return await svc.get_prediction_stats(symbol, timeframe)


# ── Model Management ────────────────────────────────────────

@router.get("/models")
async def list_models(
    model_type: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
    svc: MLEngineService = Depends(_service),
):
    """List all trained model versions."""
    return await svc.get_model_versions(model_type, symbol)

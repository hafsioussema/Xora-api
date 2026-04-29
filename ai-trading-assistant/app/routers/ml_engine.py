"""
ML Engine Router — training, inference, and model management.
"""
import asyncio
import structlog
import re
import time
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Query, HTTPException, Request

from app.dependencies import get_authenticated_user_id, get_database, limiter
from app.config import settings
from app.services.ml_engine import MLEngineService
from app.services.ml_governance import MLGovernanceService
from app.services.orchestrators import PredictionOrchestrator
from app.services.data_sources.market_client import MarketClient
from app.services.indicators import compute_rsi, compute_macd, compute_bollinger
from app.models.predictions import TrainRequest, PredictRequest

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/ml", tags=["ML Engine"])

ALLOWED_MODEL_TYPES = {"ensemble", "xgboost", "lightgbm", "lstm"}
ALLOWED_TIMEFRAMES = {"5m", "15m", "1h", "4h", "1d"}
SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{2,12}/[A-Z0-9]{2,12}$")


def _service(db=Depends(get_database)) -> MLEngineService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return MLEngineService(db)


def _get_db(db=Depends(get_database)):
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return db


def _ml_governance(db=Depends(_get_db)) -> MLGovernanceService:
    return MLGovernanceService(db)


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


def _timeframe_to_max_age(timeframe: str) -> timedelta:
    # Small buffer to avoid needless recomputation on boundary candles.
    mapping = {
        "5m": timedelta(minutes=10),
        "15m": timedelta(minutes=30),
        "1h": timedelta(hours=2),
        "4h": timedelta(hours=8),
        "1d": timedelta(days=2),
    }
    return mapping.get(timeframe, timedelta(hours=2))


def _is_stale_prediction(pred: dict | None, timeframe: str) -> bool:
    if not pred:
        return True
    raw_ts = pred.get("created_at") or pred.get("timestamp")
    if raw_ts is None:
        return True

    parsed: datetime | None = None
    if isinstance(raw_ts, datetime):
        parsed = raw_ts
    elif isinstance(raw_ts, str):
        try:
            parsed = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
        except ValueError:
            parsed = None

    if parsed is None:
        return True
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)

    age = datetime.now(timezone.utc) - parsed.astimezone(timezone.utc)
    return age > _timeframe_to_max_age(timeframe)


# ── Training ─────────────────────────────────────────────────

@router.post("/train")
@limiter.limit("2/minute")
async def train_models(
    request: Request,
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
    )


# ── Prediction ───────────────────────────────────────────────

@router.post("/predict")
@limiter.limit("10/minute")
async def predict(
    request: Request,
    body: PredictRequest,
    db=Depends(_get_db),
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
    db=Depends(get_database),
):
    """
    Get prediction with live-first behavior.
    Tries to generate a fresh prediction first (ML + fallback),
    then falls back to stored prediction if live generation fails.
    """
    started = time.perf_counter()
    symbol_normalized = _normalize_symbol(symbol)
    timeframe_validated = _validate_timeframe(timeframe)
    model_type_validated = _validate_model_type(model_type or "ensemble")
    logger.info(
        "latest_prediction_request_received",
        extra={"symbol": symbol_normalized, "timeframe": timeframe_validated, "model_type": model_type_validated},
    )

    if db is None:
        # Degraded mode fallback: infer from live candles without Mongo.
        market_client = MarketClient(
            api_key=settings.binance_api_key,
            api_secret=settings.binance_api_secret,
        )
        try:
            candles = await market_client.fetch_ohlcv(symbol=symbol_normalized, timeframe=timeframe_validated, limit=120)
        finally:
            await market_client.close()

        if not candles or len(candles) < 40:
            return {
                "status": "insufficient_data",
                "symbol": symbol_normalized,
                "timeframe": timeframe_validated,
                "message": "MongoDB unavailable and not enough live candles for fallback prediction",
            }

        candles.sort(key=lambda c: c.get("timestamp", ""))
        closes = [float(c.get("close", 0.0)) for c in candles if c.get("close") is not None]
        if len(closes) < 40:
            return {
                "status": "insufficient_data",
                "symbol": symbol_normalized,
                "timeframe": timeframe_validated,
                "message": "Invalid live candle set for fallback prediction",
            }

        rsi = compute_rsi(closes)
        macd = compute_macd(closes)
        bb = compute_bollinger(closes)

        signal = 0.0
        reasons: list[str] = []

        if rsi is not None:
            if rsi < 35:
                signal += 0.35
                reasons.append(f"RSI supportive bullish ({rsi:.1f})")
            elif rsi > 65:
                signal -= 0.35
                reasons.append(f"RSI supportive bearish ({rsi:.1f})")

        macd_hist = macd.get("macd_histogram") if isinstance(macd, dict) else None
        if isinstance(macd_hist, (int, float)):
            if macd_hist > 0:
                signal += 0.35
                reasons.append("MACD histogram positive")
            elif macd_hist < 0:
                signal -= 0.35
                reasons.append("MACD histogram negative")

        bb_percent_b = bb.get("bb_percent_b") if isinstance(bb, dict) else None
        if isinstance(bb_percent_b, (int, float)):
            if bb_percent_b < 0.2:
                signal += 0.25
                reasons.append("Price near lower Bollinger band")
            elif bb_percent_b > 0.8:
                signal -= 0.25
                reasons.append("Price near upper Bollinger band")

        if signal > 0.12:
            prediction = "bullish"
        elif signal < -0.12:
            prediction = "bearish"
        else:
            prediction = "neutral"

        confidence = round(min(0.9, 0.5 + abs(signal) * 0.35), 4)
        elapsed_ms = int((time.perf_counter() - started) * 1000)
        logger.warning(
            "latest_prediction_degraded_mode_returned",
            extra={
                "symbol": symbol_normalized,
                "timeframe": timeframe_validated,
                "prediction": prediction,
                "confidence": confidence,
                "elapsed_ms": elapsed_ms,
            },
        )
        return {
            "status": "predicted",
            "symbol": symbol_normalized,
            "timeframe": timeframe_validated,
            "prediction": prediction,
            "confidence": confidence,
            "model_type": "indicators",
            "model_version": "degraded_indicator_v1",
            "source": "degraded_no_mongo",
            "reasons": reasons,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

    # ── 1. Try stored prediction first (instant, no ML overhead) ──
    svc = MLEngineService(db)
    stored = await svc.get_latest_prediction(symbol_normalized, timeframe_validated, model_type_validated)
    if stored and stored.get("prediction") and not _is_stale_prediction(stored, timeframe_validated):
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

    if stored and stored.get("prediction"):
        logger.info(
            "latest_prediction_stored_stale_recompute",
            extra={
                "symbol": symbol_normalized,
                "timeframe": timeframe_validated,
                "model_type": model_type_validated,
                "stored_created_at": stored.get("created_at"),
                "stored_timestamp": stored.get("timestamp"),
            },
        )

    # ── 2. No stored prediction: generate live (slow path) ──
    orch = PredictionOrchestrator(db)
    try:
        live_result = await orch.predict(symbol_normalized, timeframe_validated, model_type_validated)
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


@router.post("/models/{version_id}/pin")
async def pin_model_version(
    version_id: str,
    svc: MLEngineService = Depends(_service),
):
    result = await svc.pin_model_version(version_id=version_id)
    if result.get("status") == "not_found":
        raise HTTPException(status_code=404, detail=f"Model version '{version_id}' not found")
    return result


@router.post("/models/{version_id}/rollback")
async def rollback_model_version(
    version_id: str,
    svc: MLEngineService = Depends(_service),
):
    result = await svc.rollback_model_version(version_id=version_id)
    if result.get("status") == "not_found":
        raise HTTPException(status_code=404, detail=f"Model version '{version_id}' not found")
    return result


@router.get("/governance/offline-online")
async def offline_online_validation(
    symbol: str = Query(default="HBAR/USDT"),
    timeframe: str = Query(default="1h"),
    svc: MLGovernanceService = Depends(_ml_governance),
):
    return await svc.evaluate_offline_online_degradation(
        symbol=_normalize_symbol(symbol),
        timeframe=_validate_timeframe(timeframe),
    )

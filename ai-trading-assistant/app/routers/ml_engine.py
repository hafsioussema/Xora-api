"""
ML Engine Router — training, inference, and model management.
"""
import logging
from fastapi import APIRouter, Depends, Query, HTTPException, Request
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_database, limiter
from app.services.ml_engine import MLEngineService
from app.services.orchestrators import PredictionOrchestrator
from app.models.predictions import TrainRequest, PredictRequest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/v1/ml", tags=["ML Engine"])


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> MLEngineService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return MLEngineService(db)


def _get_db(db: AsyncIOMotorDatabase = Depends(get_database)) -> AsyncIOMotorDatabase:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return db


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
    orch = PredictionOrchestrator(db)
    return await orch.predict(
        symbol=body.symbol,
        timeframe=body.timeframe,
        model_type=body.model_type,
    )


@router.get("/predictions/{symbol:path}/latest")
async def get_latest_prediction(
    symbol: str,
    timeframe: str = Query(default="1h"),
    model_type: str | None = Query(default=None),
    db: AsyncIOMotorDatabase = Depends(_get_db),
):
    """
    Get prediction with live-first behavior.
    Tries to generate a fresh prediction first (ML + fallback),
    then falls back to stored prediction if live generation fails.
    """
    orch = PredictionOrchestrator(db)
    live_result = await orch.predict(symbol, timeframe, model_type or "ensemble")
    if live_result and live_result.get("status") == "predicted" and live_result.get("prediction"):
        return live_result

    svc = MLEngineService(db)
    stored = await svc.get_latest_prediction(symbol, timeframe, model_type)
    if stored and stored.get("prediction"):
        return stored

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

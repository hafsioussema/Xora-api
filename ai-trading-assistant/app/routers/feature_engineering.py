"""
Feature Engineering Router
"""
from fastapi import APIRouter, Depends, Query, HTTPException
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_authenticated_user_id, get_database
from app.services.feature_engineering import FeatureEngineeringService
from app.models.features import ComputeRequest

router = APIRouter(
    prefix="/api/v1/features",
    tags=["Feature Engineering"],
    dependencies=[Depends(get_authenticated_user_id)],
)


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> FeatureEngineeringService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return FeatureEngineeringService(db)


@router.post("/compute")
async def compute_features(
    symbol: str = Query(default="HBAR/USDT"),
    timeframe: str = Query(default="1h"),
    lookback: int = Query(default=100, ge=30, le=500),
    force: bool = Query(default=False, description="Force recompute all"),
    svc: FeatureEngineeringService = Depends(_service),
):
    """Trigger feature computation for a single symbol + timeframe."""
    return await svc.compute_features(symbol, timeframe, lookback, force)


@router.post("/compute/batch")
async def compute_batch(
    body: ComputeRequest,
    svc: FeatureEngineeringService = Depends(_service),
):
    """Compute features across multiple timeframes at once."""
    return await svc.compute_batch(body.symbol, body.timeframes, body.lookback)


@router.get("/{symbol}")
async def get_latest_features(
    symbol: str,
    timeframe: str = Query(default="1h"),
    svc: FeatureEngineeringService = Depends(_service),
):
    """Get the latest computed features for a symbol."""
    result = await svc.get_latest_features(symbol, timeframe)
    return result or {"message": "No features found", "symbol": symbol}


@router.get("/{symbol}/history")
async def get_features_history(
    symbol: str,
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=50, le=500),
    svc: FeatureEngineeringService = Depends(_service),
):
    """Get computed feature history with pagination."""
    return await svc.get_features_history(symbol, timeframe, limit)


@router.get("/{symbol}/status")
async def get_computation_status(
    symbol: str,
    svc: FeatureEngineeringService = Depends(_service),
):
    """Show last computed timestamp and doc count per timeframe."""
    return await svc.get_computation_status(symbol)

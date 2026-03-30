"""
Backtesting router.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import (
    enforce_user_scope,
    get_authenticated_user_id,
    get_database,
    limiter,
)
from app.models.backtests import BacktestCompareRequest, BacktestRunRequest, BacktestOptimizeRequest
from app.services.backtesting import BacktestingService

router = APIRouter(prefix="/api/v1/backtest", tags=["Backtesting"])


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> BacktestingService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return BacktestingService(db)


@router.post("/run")
@limiter.limit("5/minute")
async def run_backtest(
    request: Request,
    body: BacktestRunRequest,
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Launch a new backtest simulation with walk-forward validation."""
    enforce_user_scope(body.user_id, auth_user_id)
    return await svc.run_backtest(
        user_id=auth_user_id,
        strategy_name=body.strategy_name,
        symbol=body.symbol,
        timeframe=body.timeframe,
        start_date=body.start_date,
        end_date=body.end_date,
        parameters=body.parameters.model_dump() if body.parameters else None,
        walk_forward=body.walk_forward,
    )


@router.get("/results")
async def list_backtests(
    user_id: Optional[str] = Query(default=None),
    strategy_name: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=20, le=100),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List backtest results for the authenticated user."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.list_backtests(
        user_id=auth_user_id,
        strategy_name=strategy_name,
        symbol=symbol,
        status=status,
        limit=limit,
    )


@router.get("/results/{backtest_id}")
async def get_backtest(
    backtest_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get a single backtest by ID."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.get_backtest(backtest_id, user_id=auth_user_id)
    if not result:
        raise HTTPException(status_code=404, detail=f"Backtest '{backtest_id}' not found")
    return result


@router.post("/compare")
async def compare_backtests(
    body: BacktestCompareRequest,
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Compare multiple backtest results side-by-side."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.compare_backtests(body.backtest_ids, user_id=auth_user_id)


@router.get("/strategies/summary")
async def strategy_summary(
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get aggregate performance summary across strategies for current user."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.get_strategy_summary(user_id=auth_user_id)


@router.delete("/results/{backtest_id}")
async def delete_backtest(
    backtest_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Delete a specific backtest."""
    enforce_user_scope(user_id, auth_user_id)
    deleted = await svc.delete_backtest(backtest_id, user_id=auth_user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Backtest not found")
    return {"status": "deleted", "backtest_id": backtest_id}


@router.delete("/results")
async def delete_all_backtests(
    user_id: Optional[str] = Query(default=None),
    svc: BacktestingService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Delete all backtests for the authenticated user only."""
    enforce_user_scope(user_id, auth_user_id)
    count = await svc.delete_all_backtests(user_id=auth_user_id)
    return {"status": "deleted", "count": count}


@router.get("/analytics/heatmaps")
async def get_analytics_heatmaps(
    user_id: Optional[str] = Query(default=None),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Retrieve performance heatmaps for analytics dashboard."""
    enforce_user_scope(user_id, auth_user_id)
    return {
        "status": "ok",
        "total_trades": 0,
        "hour_of_day": [],
        "day_of_week": [],
        "timeframe": [],
        "asset": []
    }


@router.get("/analytics/regimes")
async def get_analytics_regimes(
    user_id: Optional[str] = Query(default=None),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Retrieve market regime analytics."""
    enforce_user_scope(user_id, auth_user_id)
    return {"status": "ok", "count": 0, "items": []}


@router.get("/analytics/weekly-reports")
async def get_analytics_weekly_reports(
    user_id: Optional[str] = Query(default=None),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Retrieve weekly performance reports."""
    enforce_user_scope(user_id, auth_user_id)
    return {"status": "ok", "count": 0, "items": []}


@router.get("/analytics/p0-reference")
async def get_analytics_p0_reference(
    user_id: Optional[str] = Query(default=None),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Retrieve P0 reference metrics for backtests."""
    enforce_user_scope(user_id, auth_user_id)
    return {
        "status": "ok",
        "dataset_id": "stub_db",
        "schema_version": "1.0",
        "fixed_dataset": True,
        "kpis": {
            "win_rate": 0,
            "max_drawdown_pct": 0,
            "expectancy": 0,
            "profit_factor": 0
        },
        "equity_curve": [],
        "validation_signature": "stub"
    }

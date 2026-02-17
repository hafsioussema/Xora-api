"""
Backtesting Router
"""
from fastapi import APIRouter, Depends, Query, HTTPException
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_database
from app.services.backtesting import BacktestingService
from app.models.backtests import BacktestRunRequest, BacktestCompareRequest

router = APIRouter(prefix="/api/v1/backtest", tags=["Backtesting"])


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> BacktestingService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return BacktestingService(db)


# ── Run Backtest ─────────────────────────────────────────────

@router.post("/run")
async def run_backtest(
    request: BacktestRunRequest,
    svc: BacktestingService = Depends(_service),
):
    """Launch a new backtest simulation with walk-forward validation."""
    return await svc.run_backtest(
        strategy_name=request.strategy_name,
        symbol=request.symbol,
        timeframe=request.timeframe,
        start_date=request.start_date,
        end_date=request.end_date,
        parameters=request.parameters.model_dump() if request.parameters else None,
        walk_forward=request.walk_forward,
    )


# ── Query Results ────────────────────────────────────────────

@router.get("/results")
async def list_backtests(
    strategy_name: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
    status: str | None = Query(default=None),
    limit: int = Query(default=20, le=100),
    svc: BacktestingService = Depends(_service),
):
    """List backtest results."""
    return await svc.list_backtests(
        strategy_name=strategy_name,
        symbol=symbol,
        status=status,
        limit=limit,
    )


@router.get("/results/{backtest_id}")
async def get_backtest(
    backtest_id: str,
    svc: BacktestingService = Depends(_service),
):
    """Get a single backtest by ID."""
    result = await svc.get_backtest(backtest_id)
    if not result:
        raise HTTPException(status_code=404, detail=f"Backtest '{backtest_id}' not found")
    return result


# ── Compare & Summary ───────────────────────────────────────

@router.post("/compare")
async def compare_backtests(
    body: BacktestCompareRequest,
    svc: BacktestingService = Depends(_service),
):
    """Compare multiple backtest results side-by-side."""
    return await svc.compare_backtests(body.backtest_ids)


@router.get("/strategies/summary")
async def strategy_summary(
    svc: BacktestingService = Depends(_service),
):
    """Get aggregate performance summary across all strategies."""
    """Get aggregate performance summary across all strategies."""
    return await svc.get_strategy_summary()


@router.delete("/results/{backtest_id}")
async def delete_backtest(
    backtest_id: str,
    svc: BacktestingService = Depends(_service),
):
    """Delete a specific backtest."""
    deleted = await svc.delete_backtest(backtest_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Backtest not found")
    return {"status": "deleted", "backtest_id": backtest_id}


@router.delete("/results")
async def delete_all_backtests(
    svc: BacktestingService = Depends(_service),
):
    """Delete ALL backtest history."""
    count = await svc.delete_all_backtests()
    return {"status": "deleted", "count": count}

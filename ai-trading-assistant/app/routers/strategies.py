"""
Strategy router: CRUD and signal management for user strategies.
"""
from typing import Optional
import logging

from fastapi import APIRouter, Depends, HTTPException, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import (
    enforce_user_scope,
    get_authenticated_user_id,
    get_database,
)
from app.models.strategies import StrategyCreate, StrategyUpdate
from app.services.strategy_engine import StrategyService

router = APIRouter(prefix="/api/v1/strategies", tags=["Strategies"])
logger = logging.getLogger(__name__)


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> StrategyService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return StrategyService(db)


@router.post("")
async def create_strategy(
    body: StrategyCreate,
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Create a new strategy."""
    enforce_user_scope(user_id, auth_user_id)
    try:
        return await svc.create_strategy(auth_user_id, body.model_dump())
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "strategy_create_failed",
            exc_info=True,
            extra={"user_id": auth_user_id, "symbol": body.symbol, "name": body.name},
        )
        raise HTTPException(status_code=502, detail="Strategy service unavailable") from exc


@router.get("")
async def list_strategies(
    user_id: Optional[str] = Query(default=None),
    status: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
    limit: int = Query(default=50, le=100),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List all strategies for the authenticated user."""
    enforce_user_scope(user_id, auth_user_id)
    try:
        return await svc.list_strategies(
            user_id=auth_user_id,
            status=status,
            symbol=symbol,
            limit=limit,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "strategy_list_failed",
            exc_info=True,
            extra={"user_id": auth_user_id, "symbol": symbol, "status": status, "limit": limit},
        )
        raise HTTPException(status_code=502, detail="Strategy list unavailable") from exc


@router.get("/{strategy_id}")
async def get_strategy(
    strategy_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get a single strategy by ID."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.get_strategy(strategy_id, user_id=auth_user_id)
    if not result:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return result


@router.put("/{strategy_id}")
async def update_strategy(
    strategy_id: str,
    body: StrategyUpdate,
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Update a strategy. Cannot modify active strategies."""
    enforce_user_scope(user_id, auth_user_id)
    try:
        result = await svc.update_strategy(
            strategy_id,
            auth_user_id,
            {k: v for k, v in body.model_dump().items() if v is not None},
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if not result:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return result


@router.post("/{strategy_id}/enable")
async def enable_strategy(
    strategy_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Enable a strategy for monitoring."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.enable_strategy(strategy_id, user_id=auth_user_id)
    if not result:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return result


@router.post("/{strategy_id}/disable")
async def disable_strategy(
    strategy_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Disable a strategy."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.disable_strategy(strategy_id, user_id=auth_user_id)
    if not result:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return result


@router.delete("/{strategy_id}")
async def delete_strategy(
    strategy_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Delete a strategy."""
    enforce_user_scope(user_id, auth_user_id)
    deleted = await svc.delete_strategy(strategy_id, user_id=auth_user_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="Strategy not found")
    return {"status": "deleted", "strategy_id": strategy_id}


@router.post("/{strategy_id}/clone")
async def clone_strategy(
    strategy_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Clone an existing strategy."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.clone_strategy(strategy_id, auth_user_id)
    if not result:
        raise HTTPException(status_code=404, detail="Original strategy not found")
    return result


@router.post("/{strategy_id}/evaluate")
async def evaluate_strategy(
    strategy_id: str,
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Manually evaluate a strategy's entry conditions."""
    enforce_user_scope(user_id, auth_user_id)
    try:
        signal = await svc.evaluate_strategy(strategy_id, user_id=auth_user_id)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "strategy_evaluate_failed",
            exc_info=True,
            extra={"user_id": auth_user_id, "strategy_id": strategy_id},
        )
        raise HTTPException(status_code=502, detail="Strategy evaluation unavailable") from exc
    if not signal:
        return {"status": "no_signal", "message": "Entry conditions not met"}
    return signal


@router.get("/{strategy_id}/signals")
async def list_signals(
    strategy_id: str,
    status: str | None = Query(default=None),
    limit: int = Query(default=50, le=100),
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List signals generated by a strategy."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.list_signals(
        strategy_id=strategy_id,
        user_id=auth_user_id,
        status=status,
        limit=limit,
    )


@router.post("/signals/{signal_id}/confirm")
async def confirm_signal(
    signal_id: str,
    confirm: bool = Query(default=True),
    user_id: Optional[str] = Query(default=None),
    svc: StrategyService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Confirm or skip a pending signal."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.confirm_signal(signal_id, auth_user_id, confirm)
    if not result:
        raise HTTPException(status_code=404, detail="Signal not found")
    return result

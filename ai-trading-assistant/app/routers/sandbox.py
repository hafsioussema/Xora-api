"""
Sandbox router for account and order endpoints.
"""
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.dependencies import (
    enforce_user_scope,
    get_authenticated_user_id,
    get_database,
)
from app.services.sandbox import SandboxService

router = APIRouter(prefix="/api/v1/sandbox", tags=["Sandbox"])


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> SandboxService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return SandboxService(db)


class OrderRequest(BaseModel):
    """Place a market order in the sandbox."""

    symbol: str = Field(default="HBAR/USDT")
    side: str = Field(..., description="buy or sell")
    quantity: float = Field(..., gt=0)
    current_price: float | None = Field(default=None, description="Optional real-time frontend price")
    strategy_id: str | None = Field(default=None, description="Optional originating strategy id")
    signal_id: str | None = Field(default=None, description="Optional originating strategy signal id")
    timeframe: str | None = Field(default=None, description="Optional timeframe context (e.g. 1h)")
    fee_bps: float | None = Field(default=None, ge=0, description="Trading fee in bps")
    slippage_bps: float | None = Field(default=None, ge=0, description="Slippage in bps")
    spread_bps: float | None = Field(default=None, ge=0, description="Spread in bps")
    simulate_latency_ms: int | None = Field(default=None, ge=0, le=30000, description="Simulated latency in milliseconds")
    allow_partial: bool = Field(default=False, description="Allow partial fills")
    partial_fill_ratio: float | None = Field(default=None, gt=0, le=1, description="Filled ratio when partial fill is simulated")


class ClosePositionRequest(BaseModel):
    """Close an open position at market in sandbox."""

    current_price: float | None = Field(default=None, description="Optional real-time frontend price")


@router.get("/account")
async def get_account(
    user_id: Optional[str] = Query(default=None),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get sandbox portfolio with positions and PnL."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.get_portfolio(auth_user_id)


@router.get("/balance")
async def get_balance(
    user_id: Optional[str] = Query(default=None),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get sandbox balance and equity."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.get_balance(auth_user_id)


@router.get("/positions")
async def get_positions(
    user_id: Optional[str] = Query(default=None),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get open sandbox positions."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.get_positions(auth_user_id)


@router.get("/orders")
async def get_orders(
    user_id: Optional[str] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=500),
    side: Optional[str] = Query(default=None, pattern="^(buy|sell)$"),
    status: Optional[str] = Query(default=None, pattern="^(pending|partial|filled|rejected)$"),
    symbol: Optional[str] = Query(default=None),
    sort_by: str = Query(default="created_at", pattern="^(created_at|updated_at|price|amount|filled_amount)$"),
    sort_dir: str = Query(default="desc", pattern="^(asc|desc)$"),
    source: str = Query(default="orders", pattern="^(orders|trades)$"),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get latest sandbox orders/trades."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.get_trades(
        auth_user_id,
        limit=limit,
        side=side,
        status=status,
        symbol=symbol,
        sort_by=sort_by,
        sort_dir=sort_dir,
        source=source,
    )


@router.post("/order")
async def place_order(
    body: OrderRequest,
    user_id: Optional[str] = Query(default=None),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Execute a buy/sell order in the sandbox."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.execute_trade(
        symbol=body.symbol,
        action=body.side,
        amount=body.quantity,
        user_id=auth_user_id,
        current_price=body.current_price,
        strategy_id=body.strategy_id,
        signal_id=body.signal_id,
        timeframe=body.timeframe,
        fee_bps=body.fee_bps,
        slippage_bps=body.slippage_bps,
        spread_bps=body.spread_bps,
        simulate_latency_ms=body.simulate_latency_ms,
        allow_partial=body.allow_partial,
        partial_fill_ratio=body.partial_fill_ratio,
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message", "Order failed"))
    return result


@router.post("/close/{symbol:path}")
async def close_position(
    symbol: str,
    body: ClosePositionRequest,
    user_id: Optional[str] = Query(default=None),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Close the full open position for a symbol in sandbox."""
    enforce_user_scope(user_id, auth_user_id)
    result = await svc.close_position(
        symbol=symbol,
        user_id=auth_user_id,
        current_price=body.current_price,
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message", "Close position failed"))
    return result


@router.post("/account/reset")
async def reset_account(
    user_id: Optional[str] = Query(default=None),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Reset sandbox to initial balance."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.reset_portfolio(auth_user_id)

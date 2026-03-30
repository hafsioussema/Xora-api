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


@router.get("/account")
async def get_account(
    user_id: Optional[str] = Query(default=None),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get sandbox portfolio with positions and PnL."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.get_portfolio(auth_user_id)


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
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message", "Order failed"))
    return result


@router.get("/orders")
async def get_orders(
    user_id: Optional[str] = Query(default=None),
    limit: int = 100,
    symbol: Optional[str] = None,
    sort_by: str = "created_at",
    sort_dir: str = "desc",
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Retrieve historical orders for sandbox portfolio."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.get_orders(
        user_id=auth_user_id,
        limit=limit,
        symbol=symbol,
        sort_by=sort_by,
        sort_dir=sort_dir,
    )


@router.post("/account/reset")
async def reset_account(
    user_id: Optional[str] = Query(default=None),
    svc: SandboxService = Depends(_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Reset sandbox to initial balance."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.reset_portfolio(auth_user_id)

"""
Sandbox Router — REST endpoints for sandbox trading account.
Wraps the existing SandboxService for frontend access.
"""
from fastapi import APIRouter, Depends, Query, HTTPException, Body
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.dependencies import get_database
from app.services.sandbox import SandboxService

router = APIRouter(prefix="/api/v1/sandbox", tags=["Sandbox"])


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> SandboxService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return SandboxService(db)


# ── Request Bodies ───────────────────────────────────────────

class OrderRequest(BaseModel):
    """Place a market order in the sandbox."""
    symbol: str = Field(default="HBAR/USDT")
    side: str = Field(..., description="buy or sell")
    quantity: float = Field(..., gt=0)
    current_price: float | None = Field(default=None, description="Optional real-time frontend price")


class ResetRequest(BaseModel):
    """Reset sandbox account."""
    starting_balance: float = Field(default=10000.0, gt=0)


# ── Endpoints ────────────────────────────────────────────────

@router.get("/account")
async def get_account(
    user_id: str = Query(default="default"),
    svc: SandboxService = Depends(_service),
):
    """Get sandbox portfolio with positions and P&L."""
    return await svc.get_portfolio(user_id)


@router.post("/order")
async def place_order(
    body: OrderRequest,
    user_id: str = Query(default="default"),
    svc: SandboxService = Depends(_service),
):
    """Execute a buy/sell order in the sandbox."""
    result = await svc.execute_trade(
        symbol=body.symbol,
        action=body.side,
        amount=body.quantity,
        user_id=user_id,
        current_price=body.current_price,
    )
    if result.get("status") == "error":
        raise HTTPException(status_code=400, detail=result.get("message", "Order failed"))
    return result


@router.post("/account/reset")
async def reset_account(
    user_id: str = Query(default="default"),
    svc: SandboxService = Depends(_service),
):
    """Reset sandbox to initial balance."""
    return await svc.reset_portfolio(user_id)

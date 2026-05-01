"""
Social Trading API — Leaderboard, AI-verified signals, copy trading, and publisher rewards.
"""
import structlog
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_database, get_authenticated_user_id, enforce_user_scope
from app.models.social_trading import (
    TraderProfileCreate,
    SignalPublishRequest,
    SignalCloseRequest,
    FollowRequest,
    CopySettingsUpdate,
)
from app.services.social_trading_service import SocialTradingService

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/social", tags=["Social Trading"])


def _get_service(db: AsyncIOMotorDatabase = Depends(get_database)) -> SocialTradingService:
    if db is None:
        raise HTTPException(status_code=503, detail="Database unavailable")
    return SocialTradingService(db)


# ─────────────────────────────────────────────────────────────
#  Leaderboard & Feed
# ─────────────────────────────────────────────────────────────

@router.get("/leaderboard")
async def get_leaderboard(
    sort_by: str = Query(default="sharpe", description="sharpe | win_rate | pnl | ai_score | followers"),
    limit: int = Query(default=20, ge=1, le=100),
    svc: SocialTradingService = Depends(_get_service),
):
    """Public leaderboard of AI-verified traders."""
    traders = await svc.get_leaderboard(sort_by, limit)
    return {"status": "success", "traders": traders, "total": len(traders)}


@router.get("/signals/feed")
async def get_signal_feed(
    limit: int = Query(default=30, ge=1, le=100),
    svc: SocialTradingService = Depends(_get_service),
):
    """Public feed of AI-verified signals."""
    signals = await svc.get_signal_feed(limit)
    return {"status": "success", "signals": signals, "total": len(signals)}


# ─────────────────────────────────────────────────────────────
#  Trader Profile
# ─────────────────────────────────────────────────────────────

@router.get("/traders/{user_id}")
async def get_trader_profile(
    user_id: str,
    svc: SocialTradingService = Depends(_get_service),
):
    """Get a trader's public profile."""
    profile = await svc.get_or_create_profile(user_id)
    if not profile.get("is_public"):
        return {"status": "error", "message": "Trader profile is private"}
    return {"status": "success", "profile": profile}


@router.put("/profile")
async def update_trader_profile(
    payload: TraderProfileCreate,
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Update your trader profile (enable public visibility, etc.)."""
    data = payload.model_dump()
    profile = await svc.update_profile(auth_user_id, data)
    return {"status": "success", "profile": profile}


# ─────────────────────────────────────────────────────────────
#  Follow / Unfollow
# ─────────────────────────────────────────────────────────────

@router.post("/follow/{trader_id}")
async def follow_trader(
    trader_id: str,
    payload: FollowRequest,
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Follow a trader."""
    enforce_user_scope(payload.user_id, auth_user_id)
    result = await svc.follow_trader(auth_user_id, trader_id)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.delete("/follow/{trader_id}")
async def unfollow_trader(
    trader_id: str,
    user_id: Optional[str] = None,
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Unfollow a trader."""
    enforce_user_scope(user_id, auth_user_id)
    return await svc.unfollow_trader(auth_user_id, trader_id)


@router.put("/follow/{trader_id}/copy")
async def update_copy_settings(
    trader_id: str,
    payload: CopySettingsUpdate,
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Enable/configure copy-trading for a followed trader."""
    enforce_user_scope(payload.user_id, auth_user_id)
    settings = payload.copy_settings.model_dump()
    result = await svc.update_copy_settings(
        auth_user_id, trader_id, payload.copy_enabled, settings
    )
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/following")
async def get_following(
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List traders you are following."""
    following = await svc.get_following(auth_user_id)
    return {"status": "success", "following": following, "total": len(following)}


@router.get("/followers")
async def get_followers(
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """List your followers."""
    followers = await svc.get_followers(auth_user_id)
    return {"status": "success", "followers": followers, "total": len(followers)}


# ─────────────────────────────────────────────────────────────
#  AI-Verified Signals
# ─────────────────────────────────────────────────────────────

@router.post("/signals")
async def publish_signal(
    payload: SignalPublishRequest,
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Publish a trading signal — goes through AI verification."""
    enforce_user_scope(payload.user_id, auth_user_id)
    signal_data = payload.model_dump(exclude={"user_id"})
    result = await svc.publish_signal(auth_user_id, signal_data)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.put("/signals/{signal_id}/close")
async def close_signal(
    signal_id: str,
    payload: SignalCloseRequest,
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Close a signal and trigger PnL + reward calculation."""
    enforce_user_scope(payload.user_id, auth_user_id)
    result = await svc.close_signal(auth_user_id, signal_id, payload.exit_price)
    if "error" in result:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@router.get("/signals")
async def get_my_signals(
    status: Optional[str] = Query(default=None, description="open | closed"),
    limit: int = Query(default=50, ge=1, le=200),
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get your published signals."""
    signals = await svc.signals.get_trader_signals(auth_user_id, status, limit)
    return {"status": "success", "signals": signals, "total": len(signals)}


# ─────────────────────────────────────────────────────────────
#  Copy History & Rewards
# ─────────────────────────────────────────────────────────────

@router.get("/copy-history")
async def get_copy_history(
    limit: int = Query(default=50, ge=1, le=200),
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get your copy-trade history as a follower."""
    history = await svc.get_copy_history(auth_user_id, limit)
    return {"status": "success", "copies": history, "total": len(history)}


@router.get("/rewards")
async def get_rewards(
    limit: int = Query(default=50, ge=1, le=200),
    svc: SocialTradingService = Depends(_get_service),
    auth_user_id: str = Depends(get_authenticated_user_id),
):
    """Get your PCTT reward history as a signal publisher."""
    rewards = await svc.get_rewards(auth_user_id, limit)
    return {"status": "success", "rewards": rewards, "total": len(rewards)}

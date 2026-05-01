"""
Social Trading models — Pydantic schemas for AI-Verified signal publishing,
copy trading, leaderboard, and publisher rewards.
"""
from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


# ─────────────────────────────────────────────────────────────
#  Trader Profile
# ─────────────────────────────────────────────────────────────

class TraderStats(BaseModel):
    """Aggregate performance metrics for a trader."""
    total_signals: int = 0
    verified_signals: int = 0
    win_count: int = 0
    loss_count: int = 0
    win_rate: float = 0.0
    total_pnl: float = 0.0
    sharpe_ratio: float = 0.0
    max_drawdown: float = 0.0
    avg_ai_score: float = 0.0


class TraderProfileCreate(BaseModel):
    """Request body to create/update a trader profile."""
    display_name: str = Field(..., min_length=2, max_length=50)
    bio: str = Field(default="", max_length=500)
    avatar_url: str = Field(default="")
    is_public: bool = Field(default=False)


class TraderProfile(BaseModel):
    """Full trader profile stored in MongoDB."""
    user_id: str
    display_name: str = ""
    bio: str = ""
    avatar_url: str = ""
    is_public: bool = False
    stats: TraderStats = Field(default_factory=TraderStats)
    total_rewards_earned: float = 0.0
    follower_count: int = 0
    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


# ─────────────────────────────────────────────────────────────
#  Follow Relation
# ─────────────────────────────────────────────────────────────

class CopySettings(BaseModel):
    """Per-follower copy-trading configuration."""
    max_trade_size: float = Field(default=1000.0, ge=1.0, le=100000.0)
    min_ai_score: float = Field(default=0.5, ge=0.0, le=1.0)
    symbols_filter: list[str] = Field(default_factory=list, description="Empty = copy all symbols")


class FollowRelation(BaseModel):
    """A follower → trader relationship."""
    follower_id: str
    trader_id: str
    copy_enabled: bool = False
    copy_settings: CopySettings = Field(default_factory=CopySettings)
    created_at: datetime = Field(default_factory=utc_now)


class FollowRequest(BaseModel):
    """Request body to follow a trader."""
    user_id: Optional[str] = None


class CopySettingsUpdate(BaseModel):
    """Request body to update copy-trading settings."""
    user_id: Optional[str] = None
    copy_enabled: bool = True
    copy_settings: CopySettings = Field(default_factory=CopySettings)


# ─────────────────────────────────────────────────────────────
#  Social Signal (AI-Verified)
# ─────────────────────────────────────────────────────────────

AIVerdict = Literal["confirmed", "caution", "rejected"]
SignalStatus = Literal["open", "closed"]
SignalDirection = Literal["long", "short"]


class SignalPublishRequest(BaseModel):
    """Request body to publish a new signal."""
    user_id: Optional[str] = None
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    direction: SignalDirection = Field(...)
    entry_price: float = Field(..., gt=0)
    stop_loss: float = Field(default=0.0, ge=0)
    take_profit: float = Field(default=0.0, ge=0)
    reasoning: str = Field(default="", max_length=1000)


class SocialSignal(BaseModel):
    """Signal published by a trader, verified by AI."""
    signal_id: str
    trader_id: str
    symbol: str
    timeframe: str = "1h"
    direction: SignalDirection
    entry_price: float
    stop_loss: float = 0.0
    take_profit: float = 0.0
    reasoning: str = ""

    # AI Verification
    ai_score: float = 0.0
    ai_verdict: AIVerdict = "rejected"
    ai_analysis: str = ""
    source_decision_id: str = ""

    # Lifecycle
    status: SignalStatus = "open"
    exit_price: float = 0.0
    pnl: float = 0.0
    published_at: datetime = Field(default_factory=utc_now)
    closed_at: Optional[datetime] = None


class SignalCloseRequest(BaseModel):
    """Request body to close a signal."""
    user_id: Optional[str] = None
    exit_price: float = Field(..., gt=0)


# ─────────────────────────────────────────────────────────────
#  Copy Trade
# ─────────────────────────────────────────────────────────────

PCTT_FEE_TOTAL_PCT = 10.0      # 10% of profit
PCTT_FEE_PLATFORM_PCT = 7.0    # 7% to platform
PCTT_FEE_PUBLISHER_PCT = 3.0   # 3% to signal publisher


class CopyTrade(BaseModel):
    """A trade executed by copying a signal."""
    copy_id: str
    signal_id: str
    follower_id: str
    trader_id: str
    symbol: str
    direction: SignalDirection
    amount: float
    entry_price: float
    exit_price: float = 0.0
    pnl: float = 0.0
    pctt_fee_total: float = 0.0
    pctt_fee_platform: float = 0.0
    pctt_fee_publisher: float = 0.0
    status: SignalStatus = "open"
    executed_at: datetime = Field(default_factory=utc_now)
    closed_at: Optional[datetime] = None

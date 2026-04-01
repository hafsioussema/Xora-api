"""
Strategy models — Pydantic schemas for strategy CRUD and signals.
"""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class EntryRules(BaseModel):
    """Conditions that must ALL be true to enter a trade."""
    rsi_oversold: float | None = Field(default=None, description="Enter when RSI < this value")
    rsi_overbought: float | None = Field(default=None, description="Enter short when RSI > this value")
    macd_positive: bool | None = Field(default=None, description="MACD histogram > 0")
    macd_negative: bool | None = Field(default=None, description="MACD histogram < 0")
    sentiment_min: float | None = Field(default=None, description="Minimum sentiment score")
    price_above_sma: int | None = Field(default=None, description="Price above SMA(N)")
    price_below_sma: int | None = Field(default=None, description="Price below SMA(N)")
    volume_spike: float | None = Field(default=None, description="Volume > N × average")


class ExitRules(BaseModel):
    """Conditions — ANY one can trigger an exit."""
    take_profit_pct: float = Field(default=5.0, ge=0.1, le=50.0)
    stop_loss_pct: float = Field(default=2.0, ge=0.1, le=20.0)
    time_limit_days: int | None = Field(default=None, ge=1, le=365)
    trailing_stop_pct: float | None = Field(default=None, ge=0.1, le=20.0)


class PositionSizing(BaseModel):
    """How much to risk per trade."""
    method: Literal["percent", "fixed"] = "percent"
    risk_percent: float = Field(default=2.0, ge=0.1, le=100.0)
    fixed_amount: float | None = Field(default=None, ge=1.0)


class StrategyCreate(BaseModel):
    """Request body to create a new strategy."""
    name: str = Field(..., min_length=1, max_length=100)
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    description: str = Field(default="")
    entry_rules: EntryRules = Field(default_factory=EntryRules)
    exit_rules: ExitRules = Field(default_factory=ExitRules)
    position_sizing: PositionSizing = Field(default_factory=PositionSizing)
    max_trades_per_day: int = Field(default=5, ge=1, le=50)


class StrategyUpdate(BaseModel):
    """Request body to update a strategy (partial)."""
    name: str | None = None
    symbol: str | None = None
    timeframe: str | None = None
    description: str | None = None
    entry_rules: EntryRules | None = None
    exit_rules: ExitRules | None = None
    position_sizing: PositionSizing | None = None
    max_trades_per_day: int | None = None


class StrategyDocument(BaseModel):
    """Full strategy record stored in MongoDB."""
    strategy_id: str
    user_id: str = "default"
    name: str
    symbol: str = "HBAR/USDT"
    timeframe: str = "1h"
    description: str = ""
    entry_rules: EntryRules = Field(default_factory=EntryRules)
    exit_rules: ExitRules = Field(default_factory=ExitRules)
    position_sizing: PositionSizing = Field(default_factory=PositionSizing)
    max_trades_per_day: int = 5
    status: Literal["draft", "active", "paused", "disabled"] = "draft"
    version: int = 1
    stats: dict = Field(default_factory=lambda: {
        "total_signals": 0,
        "confirmed_signals": 0,
        "skipped_signals": 0,
        "win_count": 0,
        "loss_count": 0,
        "total_pnl": 0.0,
    })
    created_at: datetime = Field(default_factory=datetime.utcnow)
    updated_at: datetime = Field(default_factory=datetime.utcnow)


class StrategySignal(BaseModel):
    """A signal generated when strategy conditions are met."""
    signal_id: str
    strategy_id: str
    user_id: str = "default"
    symbol: str
    direction: Literal["long", "short"]
    entry_price: float
    suggested_qty: float = 0.0
    risk_amount_usd: float = 0.0
    stop_loss: float = 0.0
    take_profit: float = 0.0
    confidence: float = 0.0
    triggered_at: datetime = Field(default_factory=datetime.utcnow)
    status: Literal["pending", "confirmed", "skipped", "expired"] = "pending"
    confirmed_at: datetime | None = None
    trade_id: str | None = None
    reasons: list[str] = Field(default_factory=list)

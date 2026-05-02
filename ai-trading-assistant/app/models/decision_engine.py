"""Decision engine schemas used by the decision router and service."""
from __future__ import annotations

from datetime import datetime
from pydantic import BaseModel, Field


class RiskGate(BaseModel):
    status: str = Field(default="allowed")
    adjusted_fields: dict = Field(default_factory=dict)
    message: str | None = None


class DecisionRecommendRequest(BaseModel):
    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")
    user_action: str | None = None


class DecisionRecommendation(BaseModel):
    signal_id: str
    timestamp: datetime
    symbol: str
    timeframe: str
    action: str
    confidence: float
    position_size_pct: float
    stop_loss: float | None = None
    take_profit: float | None = None
    reasons: list[str] = Field(default_factory=list)
    risk_gate: RiskGate = Field(default_factory=RiskGate)

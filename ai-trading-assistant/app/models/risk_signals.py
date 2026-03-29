"""
Risk signal document schema.
"""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class RiskSignalDocument(BaseModel):
    """A risk assessment signal stored in MongoDB."""

    timestamp: datetime
    symbol: str = Field(..., examples=["HBAR/USDT"])
    timeframe: str = Field(default="1h")

    # Core outputs
    risk_score: float = Field(ge=0, le=100)
    risk_level: Literal["low", "moderate", "high", "extreme"]

    # Position sizing
    position_sizing: dict = Field(
        default_factory=dict,
        description="Position size recommendation",
    )

    # Stop loss / take profit
    stop_loss: dict = Field(
        default_factory=dict,
        description="Stop loss and take profit levels",
    )

    # Portfolio allocation
    allocation: dict = Field(
        default_factory=dict,
        description="Portfolio allocation recommendation",
    )

    # Drawdown
    drawdown: dict = Field(
        default_factory=dict,
        description="Current drawdown status",
    )

    # Inputs used (for explainability)
    prediction: str = Field(default="neutral")
    confidence: float = Field(default=0.0, ge=0, le=1)
    volatility: float = Field(default=0.0)
    sentiment_score: float = Field(default=0.0)

    created_at: datetime = Field(default_factory=datetime.utcnow)


class RiskEvaluateRequest(BaseModel):
    """Request body for risk evaluation."""

    symbol: str = Field(default="HBAR/USDT")
    timeframe: str = Field(default="1h")

    # Portfolio context
    portfolio_value: float = Field(default=10000.0, gt=0)
    current_exposure_pct: float = Field(default=0.0, ge=0, le=100)
    peak_portfolio_value: float = Field(default=10000.0, gt=0)
    current_portfolio_value: float = Field(default=10000.0, gt=0)

    # Risk preferences
    risk_per_trade_pct: float = Field(
        default=2.0, ge=0.1, le=10.0,
        description="Max % of portfolio to risk per trade",
    )
    max_exposure_pct: float = Field(
        default=25.0, ge=1, le=100,
        description="Max % of portfolio in a single asset",
    )
    max_drawdown_pct: float = Field(
        default=10.0, ge=1, le=50,
        description="Max drawdown threshold before alert",
    )

"""
Decision engine request/response contracts and P0 KPI definitions.
"""
from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


DecisionAction = Literal["buy", "sell", "wait"]
RiskGateStatus = Literal["pass", "adjusted", "blocked"]
DecisionOutcome = Literal["pending", "profit", "loss", "neutral"]
DecisionUserAction = Literal["accepted", "rejected", "modified", "expired"]
ConfidenceComparator = Literal["gte", "lte"]
AlertDeliveryChannel = Literal["in_app", "email", "webhook"]


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class DecisionRecommendRequest(BaseModel):
    """Request body for a trade recommendation."""

    symbol: str = Field(default="BTC/USDT")
    timeframe: str = Field(default="1h")

    # Portfolio context
    portfolio_value: float = Field(default=10000.0, gt=0)
    current_exposure_pct: float = Field(
        default=0.0,
        ge=0.0,
        le=100.0,
        description="Current portfolio exposure for this asset in %",
    )
    peak_portfolio_value: float = Field(default=10000.0, gt=0)
    current_portfolio_value: float = Field(default=10000.0, gt=0)

    # User risk profile knobs
    risk_per_trade_pct: float = Field(default=2.0, ge=0.1, le=10.0)
    max_exposure_pct: float = Field(default=25.0, ge=1.0, le=100.0)
    max_drawdown_pct: float = Field(default=10.0, ge=1.0, le=50.0)


class DecisionRiskGate(BaseModel):
    """Risk gate evaluation output attached to each recommendation."""

    status: RiskGateStatus
    blocked_reasons: list[str] = Field(default_factory=list)
    adjusted_fields: dict[str, float | str] = Field(default_factory=dict)


class DecisionRecommendation(BaseModel):
    """Normalized decision payload for API and persistence."""

    signal_id: str = Field(..., description="Stable id used for audit and feedback loops")
    timestamp: datetime = Field(default_factory=utc_now)

    symbol: str
    timeframe: str

    action: DecisionAction
    confidence: float = Field(
        ..., ge=0.0, le=1.0, description="0-1 calibrated confidence score"
    )

    # Optional execution plan
    position_size_pct: float = Field(default=0.0, ge=0.0, le=100.0)
    stop_loss: float | None = None
    take_profit: float | None = None

    reasons: list[str] = Field(default_factory=list)
    risk_gate: DecisionRiskGate


class DecisionHistoryDocument(BaseModel):
    """Stored recommendation with minimal context for feedback loop."""

    user_id: str
    recommendation: DecisionRecommendation

    # Captures what the user/system did with the signal.
    user_action: DecisionUserAction = "expired"
    outcome: DecisionOutcome = "pending"
    context_snapshot: dict = Field(default_factory=dict)
    rag_memory_snapshot: dict = Field(default_factory=dict)

    created_at: datetime = Field(default_factory=utc_now)
    updated_at: datetime = Field(default_factory=utc_now)


class KPIBaselineDefinition(BaseModel):
    """P0 KPI definition artifact for analytics consistency."""

    key: Literal["win_rate", "max_drawdown", "expectancy", "profit_factor"]
    formula: str
    target_min: float | None = None
    target_max: float | None = None
    unit: str = Field(default="ratio")


class DecisionOutcomeUpdateRequest(BaseModel):
    """Feedback payload linked to a decision signal id."""

    outcome: DecisionOutcome
    user_action: DecisionUserAction | None = None


class SignalQualityBucket(BaseModel):
    """Quality aggregates for a decision signal type."""

    signal_type: DecisionAction
    total: int = 0
    closed: int = 0
    pending: int = 0
    wins: int = 0
    losses: int = 0
    neutral: int = 0
    win_rate_closed: float = 0.0
    avg_confidence: float = 0.0
    avg_position_size_pct: float = 0.0


class SignalQualityReport(BaseModel):
    """P1 feedback quality report grouped by signal type."""

    generated_at: datetime = Field(default_factory=utc_now)
    total_signals: int = 0
    closed_signals: int = 0
    wins: int = 0
    losses: int = 0
    neutral: int = 0
    win_rate_closed: float = 0.0
    buckets: list[SignalQualityBucket] = Field(default_factory=list)


class DecisionExplainabilityStandard(BaseModel):
    """Standardized explainability payload required by P1."""

    decision_id: str
    symbol: str
    timeframe: str
    why_now: list[str] = Field(default_factory=list)
    why_size: dict[str, float | str | list[str]] = Field(default_factory=dict)
    why_risk: dict[str, str | list[str] | dict[str, float | str]] = Field(default_factory=dict)
    why_not_alternative: list[str] = Field(default_factory=list)
    generated_at: datetime = Field(default_factory=utc_now)


class ConfidenceAlertPreferences(BaseModel):
    """Per-user confidence alert personalization settings."""

    enabled: bool = True
    threshold: float = Field(default=0.7, ge=0.0, le=1.0)
    comparator: ConfidenceComparator = "gte"
    include_wait: bool = False
    symbol: str | None = None
    timeframe: str | None = None
    delivery_channels: list[AlertDeliveryChannel] = Field(default_factory=lambda: ["in_app"])
    email: str | None = None
    webhook_url: str | None = None


class ConfidenceAlertItem(BaseModel):
    """Confidence threshold alert item from decision history."""

    decision_id: str
    symbol: str
    timeframe: str
    action: DecisionAction
    confidence: float
    threshold: float
    comparator: ConfidenceComparator
    message: str
    delivery: list[dict[str, str | float]] = Field(default_factory=list)
    timestamp: datetime


class ConfidenceCalibrationBin(BaseModel):
    """Confidence calibration curve bin."""

    confidence_range: str
    closed: int = 0
    wins: int = 0
    observed_win_rate: float = 0.0
    avg_confidence: float = 0.0
    calibration_gap: float = 0.0


class ConfidenceCalibrationReport(BaseModel):
    """Calibration curve summary and expected calibration error proxy."""

    generated_at: datetime = Field(default_factory=utc_now)
    total_closed_signals: int = 0
    bins: list[ConfidenceCalibrationBin] = Field(default_factory=list)
    avg_confidence: float = 0.0
    observed_win_rate: float = 0.0
    expected_calibration_error: float = 0.0


class ConfidenceDriftMonitor(BaseModel):
    """Simple drift monitor for confidence calibration over time."""

    generated_at: datetime = Field(default_factory=utc_now)
    baseline_window_days: int = 0
    recent_window_days: int = 0
    baseline_avg_confidence: float = 0.0
    recent_avg_confidence: float = 0.0
    baseline_win_rate: float = 0.0
    recent_win_rate: float = 0.0
    baseline_ece: float = 0.0
    recent_ece: float = 0.0
    confidence_shift: float = 0.0
    win_rate_shift: float = 0.0
    ece_shift: float = 0.0
    drift_detected: bool = False

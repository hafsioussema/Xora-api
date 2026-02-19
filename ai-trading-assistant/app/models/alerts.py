"""
Alert document schema.
"""
from datetime import datetime
from typing import Literal
from pydantic import BaseModel, Field


class AlertDocument(BaseModel):
    """Risk / system alert."""

    alert_id: str
    type: Literal["risk_breach", "data_stale", "model_drift", "system", "custom"] = "custom"
    severity: Literal["low", "medium", "high", "critical"] = "medium"
    symbol: str | None = None
    message: str
    metadata: dict = Field(default_factory=dict)
    acknowledged: bool = False
    created_at: datetime = Field(default_factory=datetime.utcnow)
    acknowledged_at: datetime | None = None


class AlertQuery(BaseModel):
    """Query parameters for alerts."""

    symbol: str | None = None
    type: str | None = None
    severity: str | None = None
    acknowledged: bool | None = None
    limit: int = Field(default=50, le=200)

"""
External signal document schema.
Stores non-price external market context like dominance and macro indicators.
"""
from datetime import datetime

from pydantic import BaseModel, Field


class ExternalSignalDocument(BaseModel):
    """Single external signal data point."""

    timestamp: datetime
    symbol: str = Field(..., examples=["BTC", "GLOBAL"])
    source: str = Field(..., examples=["coingecko", "fred"])
    signal_type: str = Field(..., examples=["btc_dominance", "vix", "dxy", "us10y"])
    value: float
    unit: str | None = None
    metadata: dict = Field(default_factory=dict)


class ExternalSignalQuery(BaseModel):
    """Query parameters for external signal lookup."""

    symbol: str
    source: str | None = None
    signal_type: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    limit: int = Field(default=100, le=1000)
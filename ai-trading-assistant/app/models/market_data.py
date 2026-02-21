"""
Market data (OHLCV) document schema.
Stored in a MongoDB time-series collection.
"""
from datetime import datetime
from pydantic import BaseModel, Field


class MarketDataDocument(BaseModel):
    """Single OHLCV candle."""

    timestamp: datetime
    symbol: str = Field(..., examples=["HBAR/USDT"])
    timeframe: str = Field(..., examples=["1h", "4h", "1d"])
    open: float
    high: float
    low: float
    close: float
    volume: float
    source: str = Field(default="binance", examples=["binance", "coinbase"])


class MarketDataQuery(BaseModel):
    """Query parameters for market data lookup."""

    symbol: str
    timeframe: str = "1h"
    start: datetime | None = None
    end: datetime | None = None
    limit: int = Field(default=100, le=1000)

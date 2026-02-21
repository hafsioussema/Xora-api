"""
Computed feature vector document schema.
"""
from datetime import datetime
from pydantic import BaseModel, Field


class FeaturesDocument(BaseModel):
    """Feature vector computed from raw data for a given symbol + timeframe."""

    timestamp: datetime
    symbol: str = Field(..., examples=["HBAR/USDT"])
    timeframe: str = Field(..., examples=["1h", "4h"])
    feature_set_version: str = Field(default="v2")
    features: dict[str, float | int | None] = Field(
        default_factory=dict,
        description="Key-value map of feature names to computed values",
        examples=[
            {
                # Technical indicators
                "rsi_14": 58.3,
                "macd_line": 0.0012,
                "macd_signal": 0.0008,
                "macd_histogram": 0.0004,
                "bb_upper": 0.085,
                "bb_middle": 0.082,
                "bb_lower": 0.079,
                "bb_width": 0.073,
                "bb_percent_b": 0.65,
                "volatility_20": 0.023,
                # Volume
                "volume_ratio": 1.15,
                "volume_sma": 11800000,
                "volume_zscore": 0.45,
                # Lag / returns
                "return_1": 0.012,
                "return_3": -0.005,
                "return_7": 0.034,
                "close_lag_1": 0.082,
                "close_lag_3": 0.081,
                # Time
                "hour_sin": 0.5,
                "hour_cos": 0.866,
                "dow_sin": 0.975,
                "dow_cos": -0.223,
                "is_weekend": 0,
                # Sentiment + on-chain
                "sentiment_score": 0.72,
                "sentiment_volume": 45,
                "onchain_supply": 43003138665.0,
                "onchain_activity": 1.0,
            }
        ],
    )
    created_at: datetime = Field(default_factory=datetime.utcnow)


class FeaturesQuery(BaseModel):
    """Query parameters for feature lookups."""

    symbol: str
    timeframe: str = "1h"
    feature_set_version: str | None = None
    limit: int = Field(default=10, le=500)


class ComputeRequest(BaseModel):
    """Request body for batch feature computation."""

    symbol: str = Field(default="HBAR/USDT", examples=["HBAR/USDT"])
    timeframes: list[str] = Field(
        default=["1h"],
        examples=[["1h", "4h", "1d"]],
    )
    lookback: int = Field(
        default=100,
        ge=30,
        le=500,
        description="Number of candles to consider for indicator computation",
    )

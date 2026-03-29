"""
On-chain metrics document schema (Hedera network).
Stored in a MongoDB time-series collection.
"""
from datetime import datetime
from pydantic import BaseModel, Field


class OnchainMetricsDocument(BaseModel):
    """Single on-chain metric data point."""

    timestamp: datetime
    symbol: str = Field(..., examples=["HBAR"])
    metric_type: str = Field(
        ...,
        examples=["active_accounts", "transaction_count", "tvl", "staking_ratio"],
    )
    value: float
    network: str = Field(default="hedera_mainnet")
    source: str = Field(default="mirror_node")


class OnchainMetricsQuery(BaseModel):
    """Query parameters for on-chain metrics lookup."""

    symbol: str
    metric_type: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    limit: int = Field(default=100, le=1000)

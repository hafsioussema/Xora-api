"""
Sentiment data document schema.
Stored in a MongoDB time-series collection.
"""
from datetime import datetime
from pydantic import BaseModel, Field


class SentimentDataDocument(BaseModel):
    """Single sentiment data point from social / news sources."""

    timestamp: datetime
    symbol: str = Field(..., examples=["HBAR"])
    source: str = Field(..., examples=["twitter", "reddit", "news"])
    sentiment_score: float = Field(..., ge=-1.0, le=1.0)
    volume: int = Field(default=0, description="Number of mentions / posts")
    keywords: list[str] = Field(default_factory=list)


class SentimentDataQuery(BaseModel):
    """Query parameters for sentiment data lookup."""

    symbol: str
    source: str | None = None
    start: datetime | None = None
    end: datetime | None = None
    limit: int = Field(default=100, le=1000)

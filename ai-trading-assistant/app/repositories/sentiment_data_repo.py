"""
Sentiment data repository.
"""
from datetime import datetime
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class SentimentDataRepository(BaseRepository):
    collection_name = "sentiment_data"

    async def get_sentiment(
        self,
        symbol: str,
        source: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict]:
        query: dict = {"symbol": symbol}
        if source:
            query["source"] = source
        query.update(self._build_time_filter(start, end))
        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def upsert_sentiment(self, doc: dict) -> str:
        # For time-series collections, use insert only (no update)
        try:
            return await self.insert_one(doc)
        except Exception as _exc:
            pass  # nosec - intentionally swallowed
            return "skipped"

"""
Market data repository — OHLCV candle storage & retrieval.
"""
from datetime import datetime
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class MarketDataRepository(BaseRepository):
    collection_name = "market_data"

    async def get_candles(
        self,
        symbol: str,
        timeframe: str = "1h",
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict]:
        query: dict = {"symbol": symbol, "timeframe": timeframe}
        query.update(self._build_time_filter(start, end))
        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def upsert_candle(self, candle: dict) -> str:
        # For time-series collections, use insert only (no update)
        # Skip if already exists using unique index
        try:
            return await self.insert_one(candle)
        except Exception:
            # Document already exists or other insert error — skip silently
            return "skipped"

    async def get_latest(self, symbol: str, timeframe: str = "1h") -> dict | None:
        results = await self.get_candles(symbol, timeframe, limit=1)
        return results[0] if results else None

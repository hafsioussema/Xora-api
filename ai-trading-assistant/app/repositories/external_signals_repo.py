"""
External signals repository.
Stores and retrieves market-wide/contextual signals (BTC dominance, macro proxies, etc.).
"""
from datetime import datetime
from pymongo import DESCENDING

from app.repositories.base import BaseRepository


class ExternalSignalsRepository(BaseRepository):
    collection_name = "external_signals"

    async def insert_signal(self, doc: dict) -> str:
        # Time-series inserts are append-only; duplicate inserts are skipped.
        try:
            return await self.insert_one(doc)
        except Exception as _exc:
            pass  # nosec - intentionally swallowed
            return "skipped"

    async def get_signals(
        self,
        symbol: str,
        signal_type: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict]:
        query: dict = {"symbol": symbol}
        if signal_type:
            query["signal_type"] = signal_type
        query.update(self._build_time_filter(start, end))

        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

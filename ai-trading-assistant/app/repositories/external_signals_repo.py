"""
External signals repository.
"""
from datetime import datetime

from pymongo import DESCENDING

from app.repositories.base import BaseRepository


class ExternalSignalsRepository(BaseRepository):
    collection_name = "external_signals"

    async def get_signals(
        self,
        symbol: str,
        source: str | None = None,
        signal_type: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict]:
        query: dict = {"symbol": symbol}
        if source:
            query["source"] = source
        if signal_type:
            query["signal_type"] = signal_type
        query.update(self._build_time_filter(start, end))
        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def insert_signal(self, doc: dict) -> str:
        return await self.insert_one(doc)
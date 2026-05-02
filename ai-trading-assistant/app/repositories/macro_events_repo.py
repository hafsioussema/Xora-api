"""Macro events repository."""
from datetime import datetime
from pymongo import ASCENDING, DESCENDING

from app.repositories.base import BaseRepository


class MacroEventsRepository(BaseRepository):
    collection_name = "macro_events"

    async def upsert_event(self, doc: dict) -> str:
        return await self.upsert_one({"event_id": doc["event_id"]}, doc)

    async def list_upcoming(
        self,
        *,
        start: datetime,
        end: datetime,
        countries: list[str] | None = None,
        min_impact: str | None = None,
        limit: int = 200,
    ) -> list[dict]:
        query: dict = {
            "timestamp": {"$gte": start, "$lte": end},
        }
        if countries:
            query["country"] = {"$in": [c.upper() for c in countries]}
        if min_impact:
            order = {"low": 1, "medium": 2, "high": 3}
            threshold = order.get(min_impact.lower(), 1)
            allowed = [k for k, v in order.items() if v >= threshold]
            query["impact"] = {"$in": allowed}

        return await self.find_many(query, sort=[("timestamp", ASCENDING)], limit=limit)

    async def list_recent(self, limit: int = 200) -> list[dict]:
        return await self.find_many({}, sort=[("timestamp", DESCENDING)], limit=limit)

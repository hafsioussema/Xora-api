"""
Risk signals repository — stores risk assessment results.
"""
from datetime import datetime
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class RiskSignalsRepository(BaseRepository):
    collection_name = "risk_signals"

    async def save_signal(self, doc: dict) -> str:
        """Upsert a risk signal by symbol + timeframe + timestamp."""
        return await self.upsert_one(
            {
                "symbol": doc["symbol"],
                "timeframe": doc["timeframe"],
                "timestamp": doc["timestamp"],
            },
            doc,
        )

    async def get_latest(
        self, symbol: str, timeframe: str = "1h"
    ) -> dict | None:
        results = await self.find_many(
            {"symbol": symbol, "timeframe": timeframe},
            sort=[("timestamp", DESCENDING)],
            limit=1,
        )
        return results[0] if results else None

    async def get_history(
        self,
        symbol: str,
        timeframe: str = "1h",
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 50,
    ) -> list[dict]:
        query: dict = {"symbol": symbol, "timeframe": timeframe}
        query.update(self._build_time_filter(start, end))
        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def get_risk_summary(self, symbol: str) -> dict:
        """Aggregate risk level distribution."""
        pipeline = [
            {"$match": {"symbol": symbol}},
            {"$sort": {"timestamp": -1}},
            {"$limit": 100},
            {"$group": {
                "_id": "$risk_level",
                "count": {"$sum": 1},
                "avg_score": {"$avg": "$risk_score"},
            }},
        ]
        results = await self.aggregate(pipeline)
        return {
            r["_id"]: {"count": r["count"], "avg_score": round(r["avg_score"], 1)}
            for r in results
        }

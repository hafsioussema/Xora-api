"""
Strategies repository — CRUD for strategy documents and signals.
"""
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class StrategiesRepository(BaseRepository):
    collection_name = "strategies"

    async def create_strategy(self, doc: dict) -> str:
        return await self.insert_one(doc)

    async def get_by_id(self, strategy_id: str) -> dict | None:
        return await self.find_one({"strategy_id": strategy_id})

    async def list_strategies(
        self,
        user_id: str = "default",
        status: str | None = None,
        symbol: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        query: dict = {"user_id": user_id}
        if status:
            query["status"] = status
        if symbol:
            query["symbol"] = symbol
        return await self.find_many(
            query,
            sort=[("created_at", DESCENDING)],
            limit=limit,
        )

    async def update_strategy(self, strategy_id: str, update: dict) -> int:
        return await self.update_one({"strategy_id": strategy_id}, update)

    async def delete_strategy(self, strategy_id: str) -> int:
        return await self.delete_one({"strategy_id": strategy_id})

    async def get_active_strategies(self) -> list[dict]:
        """Get all currently active strategies for scheduler monitoring."""
        return await self.find_many(
            {"status": "active"},
            sort=[("created_at", DESCENDING)],
            limit=100,
        )


class StrategySignalsRepository(BaseRepository):
    collection_name = "strategy_signals"

    async def create_signal(self, doc: dict) -> str:
        return await self.insert_one(doc)

    async def get_by_id(self, signal_id: str) -> dict | None:
        return await self.find_one({"signal_id": signal_id})

    async def list_signals(
        self,
        strategy_id: str | None = None,
        user_id: str = "default",
        status: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        query: dict = {"user_id": user_id}
        if strategy_id:
            query["strategy_id"] = strategy_id
        if status:
            query["status"] = status
        return await self.find_many(
            query,
            sort=[("triggered_at", DESCENDING)],
            limit=limit,
        )

    async def update_signal(self, signal_id: str, update: dict) -> int:
        return await self.update_one({"signal_id": signal_id}, update)

    async def get_strategy_stats(self, strategy_id: str) -> dict:
        """Get signal statistics for a strategy."""
        pipeline = [
            {"$match": {"strategy_id": strategy_id}},
            {"$group": {
                "_id": "$strategy_id",
                "total_signals": {"$sum": 1},
                "confirmed": {"$sum": {"$cond": [{"$eq": ["$status", "confirmed"]}, 1, 0]}},
                "skipped": {"$sum": {"$cond": [{"$eq": ["$status", "skipped"]}, 1, 0]}},
                "pending": {"$sum": {"$cond": [{"$eq": ["$status", "pending"]}, 1, 0]}},
            }},
        ]
        results = await self.aggregate(pipeline)
        return results[0] if results else {
            "total_signals": 0, "confirmed": 0, "skipped": 0, "pending": 0
        }

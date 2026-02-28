"""
Strategies repository — CRUD for strategy documents and signals.
"""
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class StrategiesRepository(BaseRepository):
    collection_name = "strategies"

    async def create_strategy(self, doc: dict) -> str:
        return await self.insert_one(doc)

    async def get_by_id(self, strategy_id: str, user_id: str | None = None) -> dict | None:
        query: dict = {"strategy_id": strategy_id}
        if user_id:
            query["user_id"] = user_id
        return await self.find_one(query)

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

    async def update_strategy(self, strategy_id: str, update: dict, user_id: str | None = None) -> int:
        query: dict = {"strategy_id": strategy_id}
        if user_id:
            query["user_id"] = user_id
        return await self.update_one(query, update)

    async def delete_strategy(self, strategy_id: str, user_id: str | None = None) -> int:
        query: dict = {"strategy_id": strategy_id}
        if user_id:
            query["user_id"] = user_id
        return await self.delete_one(query)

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

    async def get_by_id(self, signal_id: str, user_id: str | None = None) -> dict | None:
        query: dict = {"signal_id": signal_id}
        if user_id:
            query["user_id"] = user_id
        return await self.find_one(query)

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

    async def update_signal(self, signal_id: str, update: dict, user_id: str | None = None) -> int:
        query: dict = {"signal_id": signal_id}
        if user_id:
            query["user_id"] = user_id
        return await self.update_one(query, update)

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

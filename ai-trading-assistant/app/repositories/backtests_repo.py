"""
Backtests repository.
"""
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class BacktestsRepository(BaseRepository):
    collection_name = "backtests"

    async def create_backtest(self, doc: dict) -> str:
        return await self.insert_one(doc)

    async def get_by_id(self, backtest_id: str, user_id: str | None = None) -> dict | None:
        query: dict = {"backtest_id": backtest_id}
        if user_id:
            query["user_id"] = user_id
        return await self.find_one(query)

    async def list_backtests(
        self,
        user_id: str,
        strategy_name: str | None = None,
        symbol: str | None = None,
        status: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        query: dict = {"user_id": user_id}
        if strategy_name:
            query["strategy_name"] = strategy_name
        if symbol:
            query["symbol"] = symbol
        if status:
            query["status"] = status
        return await self.find_many(
            query,
            sort=[("created_at", DESCENDING)],
            limit=limit,
        )

    async def update_status(
        self,
        backtest_id: str,
        status: str,
        results: dict | None = None,
        user_id: str | None = None,
    ) -> int:
        update: dict = {"status": status}
        if results:
            update["results"] = results
        query: dict = {"backtest_id": backtest_id}
        if user_id:
            query["user_id"] = user_id
        return await self.update_one(query, update)

    async def update_full(self, backtest_id: str, update: dict, user_id: str | None = None) -> int:
        """Update any fields on a backtest document."""
        query: dict = {"backtest_id": backtest_id}
        if user_id:
            query["user_id"] = user_id
        return await self.update_one(query, update)

    async def get_best_by_metric(
        self,
        symbol: str,
        metric: str = "results.sharpe_ratio",
        limit: int = 5,
        user_id: str | None = None,
    ) -> list[dict]:
        """Get top-performing backtests by a given metric."""
        query: dict = {"symbol": symbol, "status": "completed"}
        if user_id:
            query["user_id"] = user_id
        return await self.find_many(
            query,
            sort=[(metric, DESCENDING)],
            limit=limit,
        )

    async def get_strategy_summary(self, user_id: str) -> list[dict]:
        """Aggregate performance across strategies."""
        pipeline = [
            {"$match": {"status": "completed", "user_id": user_id}},
            {"$group": {
                "_id": "$strategy_name",
                "count": {"$sum": 1},
                "avg_sharpe": {"$avg": "$results.sharpe_ratio"},
                "avg_win_rate": {"$avg": "$results.win_rate"},
                "avg_return": {"$avg": "$results.total_return_pct"},
                "best_return": {"$max": "$results.total_return_pct"},
            }},
            {"$sort": {"avg_sharpe": -1}},
        ]
        return await self.aggregate(pipeline)

    async def delete_backtest(self, backtest_id: str, user_id: str) -> int:
        return await self.delete_one({"backtest_id": backtest_id, "user_id": user_id})

    async def delete_all(self, user_id: str) -> int:
        return await self.delete_many({"user_id": user_id})

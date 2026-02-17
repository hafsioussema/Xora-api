"""
Predictions repository — ML prediction storage & retrieval.
"""
from datetime import datetime
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class PredictionsRepository(BaseRepository):
    collection_name = "predictions"

    async def get_predictions(
        self,
        symbol: str,
        timeframe: str = "1h",
        model_type: str | None = None,
        limit: int = 50,
    ) -> list[dict]:
        query: dict = {"symbol": symbol, "timeframe": timeframe}
        if model_type:
            query["model_type"] = model_type
        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def save_prediction(self, doc: dict) -> str:
        return await self.upsert_one(
            {
                "symbol": doc["symbol"],
                "timeframe": doc["timeframe"],
                "timestamp": doc["timestamp"],
                "model_type": doc["model_type"],
            },
            doc,
        )

    async def get_latest(
        self, symbol: str, timeframe: str = "1h", model_type: str | None = None
    ) -> dict | None:
        results = await self.get_predictions(symbol, timeframe, model_type, limit=1)
        return results[0] if results else None

    async def get_accuracy_stats(self, symbol: str, timeframe: str = "1h") -> dict:
        """Aggregate prediction distribution by label."""
        pipeline = [
            {"$match": {"symbol": symbol, "timeframe": timeframe}},
            {"$group": {"_id": "$prediction", "count": {"$sum": 1}}},
        ]
        results = await self.aggregate(pipeline)
        return {r["_id"]: r["count"] for r in results}

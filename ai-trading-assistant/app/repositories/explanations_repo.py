"""
Explanations repository — stores prediction explanations.
"""
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class ExplanationsRepository(BaseRepository):
    collection_name = "explanations"

    async def save_explanation(self, doc: dict) -> str:
        """Upsert by prediction_id (one explanation per prediction)."""
        return await self.upsert_one(
            {"prediction_id": doc["prediction_id"]},
            doc,
        )

    async def get_by_prediction(self, prediction_id: str) -> dict | None:
        return await self.find_one({"prediction_id": prediction_id})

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
        limit: int = 20,
    ) -> list[dict]:
        return await self.find_many(
            {"symbol": symbol, "timeframe": timeframe},
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def get_feature_frequency(self, symbol: str, limit: int = 10) -> list[dict]:
        """Find which features appear most often as top importances."""
        pipeline = [
            {"$match": {"symbol": symbol}},
            {"$unwind": "$feature_importances"},
            {"$group": {
                "_id": "$feature_importances.feature_name",
                "count": {"$sum": 1},
                "avg_importance": {"$avg": "$feature_importances.importance"},
            }},
            {"$sort": {"count": -1}},
            {"$limit": limit},
        ]
        return await self.aggregate(pipeline)

"""
Model versions repository — tracks trained model metadata.
"""
from datetime import datetime
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class ModelVersionsRepository(BaseRepository):
    collection_name = "model_versions"

    async def save_version(self, doc: dict) -> str:
        return await self.upsert_one(
            {"version_id": doc["version_id"]},
            doc,
        )

    async def get_active_version(
        self, model_type: str, symbol: str, timeframe: str = "1h"
    ) -> dict | None:
        """Get the currently active model version for a given type."""
        return await self.find_one({
            "model_type": model_type,
            "symbol": symbol,
            "timeframe": timeframe,
            "is_active": True,
        })

    async def get_all_versions(
        self,
        model_type: str | None = None,
        symbol: str | None = None,
        limit: int = 20,
    ) -> list[dict]:
        query: dict = {}
        if model_type:
            query["model_type"] = model_type
        if symbol:
            query["symbol"] = symbol
        return await self.find_many(
            query,
            sort=[("created_at", DESCENDING)],
            limit=limit,
        )

    async def deactivate_previous(
        self, model_type: str, symbol: str, timeframe: str
    ) -> None:
        """Deactivate all previous versions of a model type."""
        await self.collection.update_many(
            {
                "model_type": model_type,
                "symbol": symbol,
                "timeframe": timeframe,
                "is_active": True,
            },
            {"$set": {"is_active": False}},
        )

    async def get_version_by_id(self, version_id: str) -> dict | None:
        return await self.find_one({"version_id": version_id})

    async def pin_version(self, *, version_id: str, model_type: str, symbol: str, timeframe: str) -> bool:
        await self.collection.update_many(
            {
                "model_type": model_type,
                "symbol": symbol,
                "timeframe": timeframe,
            },
            {"$set": {"is_pinned": False, "pinned_at": None}},
        )
        result = await self.collection.update_one(
            {"version_id": version_id},
            {"$set": {"is_active": True, "is_pinned": True, "pinned_at": datetime.utcnow()}},
        )
        return result.modified_count > 0

    async def rollback_to_version(self, *, version_id: str, model_type: str, symbol: str, timeframe: str) -> bool:
        await self.deactivate_previous(model_type=model_type, symbol=symbol, timeframe=timeframe)
        result = await self.collection.update_one(
            {"version_id": version_id, "model_type": model_type, "symbol": symbol, "timeframe": timeframe},
            {"$set": {"is_active": True, "rolled_back_at": datetime.utcnow()}},
        )
        return result.modified_count > 0

"""
Features repository — computed feature vectors.
"""
from datetime import datetime
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class FeaturesRepository(BaseRepository):
    collection_name = "features"

    async def get_features(
        self,
        symbol: str,
        timeframe: str = "1h",
        version: str | None = None,
        limit: int = 10,
    ) -> list[dict]:
        query: dict = {"symbol": symbol, "timeframe": timeframe}
        if version:
            query["feature_set_version"] = version
        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def get_features_range(
        self,
        symbol: str,
        timeframe: str = "1h",
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 500,
    ) -> list[dict]:
        """Get features within a time range."""
        query: dict = {"symbol": symbol, "timeframe": timeframe}
        query.update(self._build_time_filter(start, end))
        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def upsert_features(self, doc: dict) -> str:
        return await self.upsert_one(
            {
                "symbol": doc["symbol"],
                "timeframe": doc["timeframe"],
                "timestamp": doc["timestamp"],
            },
            doc,
        )

    async def get_latest(self, symbol: str, timeframe: str = "1h") -> dict | None:
        results = await self.get_features(symbol, timeframe, limit=1)
        return results[0] if results else None

    async def get_last_computed_timestamp(
        self, symbol: str, timeframe: str = "1h"
    ) -> datetime | None:
        """
        Get the timestamp of the most recently computed feature.
        Used for incremental computation — only process candles after this.
        """
        latest = await self.get_latest(symbol, timeframe)
        return latest["timestamp"] if latest else None

    async def get_computation_status(
        self, symbol: str, timeframes: list[str] | None = None
    ) -> dict[str, dict]:
        """
        Return the last computed timestamp and doc count per timeframe.
        """
        tfs = timeframes or ["1h", "4h", "1d"]
        status = {}
        for tf in tfs:
            latest = await self.get_latest(symbol, tf)
            count = await self.count({"symbol": symbol, "timeframe": tf})
            status[tf] = {
                "last_computed": latest["timestamp"].isoformat() if latest else None,
                "total_documents": count,
                "version": latest.get("feature_set_version") if latest else None,
            }
        return status

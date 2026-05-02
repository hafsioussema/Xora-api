"""
On-chain metrics repository — Hedera network data.
"""
from datetime import datetime
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class OnchainMetricsRepository(BaseRepository):
    collection_name = "onchain_metrics"

    async def get_metrics(
        self,
        symbol: str,
        metric_type: str | None = None,
        start: datetime | None = None,
        end: datetime | None = None,
        limit: int = 100,
    ) -> list[dict]:
        query: dict = {"symbol": symbol}
        if metric_type:
            query["metric_type"] = metric_type
        query.update(self._build_time_filter(start, end))
        return await self.find_many(
            query,
            sort=[("timestamp", DESCENDING)],
            limit=limit,
        )

    async def upsert_metric(self, doc: dict) -> str:
        # For time-series collections, use insert only (no update)
        try:
            return await self.insert_one(doc)
        except Exception as _exc:
            pass  # nosec - intentionally swallowed
            return "skipped"

    async def get_latest(self, symbol: str, metric_type: str) -> dict | None:
        results = await self.get_metrics(symbol, metric_type, limit=1)
        return results[0] if results else None

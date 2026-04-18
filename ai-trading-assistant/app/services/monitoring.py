"""
Monitoring Service
Exposes health checks, data freshness, and collection statistics.
"""
import structlog
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

logger = structlog.get_logger(__name__)

# Collections to monitor and their acceptable staleness (seconds)
FRESHNESS_THRESHOLDS: dict[str, int] = {
    "market_data": 600,       # 10 minutes
    "onchain_metrics": 3600,  # 1 hour
    "sentiment_data": 1800,   # 30 minutes
    "features": 900,          # 15 minutes
    "predictions": 900,       # 15 minutes
}


class MonitoringService:
    """Health checks, data freshness, and system stats."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    async def health_check(self) -> dict:
        """Basic health / readiness check."""
        try:
            # Ping MongoDB
            await self.db.command("ping")
            mongo_ok = True
        except Exception:
            mongo_ok = False

        return {
            "status": "healthy" if mongo_ok else "degraded",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "services": {
                "mongodb": "connected" if mongo_ok else "disconnected",
            },
        }

    async def data_freshness(self) -> dict:
        """Check when each critical collection was last updated."""
        now = datetime.now(timezone.utc)
        report: dict = {}

        for col_name, threshold_secs in FRESHNESS_THRESHOLDS.items():
            collection = self.db[col_name]
            latest = await collection.find_one(
                {}, sort=[("timestamp", -1)], projection={"timestamp": 1, "_id": 0}
            )
            if latest and "timestamp" in latest:
                ts: datetime = latest["timestamp"]
                age_secs = (now - ts.replace(tzinfo=timezone.utc)).total_seconds()
                report[col_name] = {
                    "last_update": ts.isoformat(),
                    "age_seconds": round(age_secs, 1),
                    "threshold_seconds": threshold_secs,
                    "stale": age_secs > threshold_secs,
                }
            else:
                report[col_name] = {
                    "last_update": None,
                    "age_seconds": None,
                    "threshold_seconds": threshold_secs,
                    "stale": True,
                }

        return report

    async def collection_stats(self) -> dict:
        """Return document counts and storage stats per collection."""
        all_collections = await self.db.list_collection_names()
        stats: dict = {}

        for col_name in sorted(all_collections):
            if col_name.startswith("system."):
                continue
            count = await self.db[col_name].count_documents({})
            stats[col_name] = {"document_count": count}

        return stats

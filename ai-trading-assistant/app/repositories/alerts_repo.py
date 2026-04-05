"""
Alerts repository.
"""
from datetime import datetime
from pymongo import DESCENDING
from app.repositories.base import BaseRepository


class AlertsRepository(BaseRepository):
    collection_name = "alerts"

    async def create_alert(self, doc: dict) -> str:
        return await self.insert_one(doc)

    async def get_by_id(self, alert_id: str) -> dict | None:
        return await self.find_one({"alert_id": alert_id})

    async def list_alerts(
        self,
        symbol: str | None = None,
        alert_type: str | None = None,
        severity: str | None = None,
        acknowledged: bool | None = None,
        limit: int = 50,
    ) -> list[dict]:
        query: dict = {}
        if symbol:
            query["symbol"] = symbol
        if alert_type:
            query["type"] = alert_type
        if severity:
            query["severity"] = severity
        if acknowledged is not None:
            query["acknowledged"] = acknowledged
        return await self.find_many(
            query,
            sort=[("created_at", DESCENDING)],
            limit=limit,
        )

    async def acknowledge(self, alert_id: str) -> int:
        return await self.update_one(
            {"alert_id": alert_id},
            {"acknowledged": True, "acknowledged_at": datetime.utcnow()},
        )

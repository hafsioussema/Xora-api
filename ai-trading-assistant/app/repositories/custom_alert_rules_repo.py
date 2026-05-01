"""Custom alert rules repository."""
from datetime import datetime
from pymongo import DESCENDING

from app.repositories.base import BaseRepository


class CustomAlertRulesRepository(BaseRepository):
    collection_name = "custom_alert_rules"

    async def create_rule(self, doc: dict) -> str:
        return await self.insert_one(doc)

    async def list_rules(self, user_id: str, active_only: bool = True, limit: int = 100) -> list[dict]:
        query: dict = {"user_id": user_id}
        if active_only:
            query["is_active"] = True
        return await self.find_many(query, sort=[("created_at", DESCENDING)], limit=limit)

    async def get_rule(self, user_id: str, rule_id: str) -> dict | None:
        return await self.find_one({"user_id": user_id, "rule_id": rule_id})

    async def list_for_symbol(self, symbol: str, timeframe: str, active_only: bool = True) -> list[dict]:
        query: dict = {"symbol": symbol, "timeframe": timeframe}
        if active_only:
            query["is_active"] = True
        return await self.find_many(query, sort=[("created_at", DESCENDING)], limit=500)

    async def acknowledge_trigger(self, rule_id: str, at: datetime) -> int:
        result = await self.collection.update_one(
            {"rule_id": rule_id},
            {
                "$set": {
                    "last_triggered_at": at,
                    "updated_at": at,
                },
                "$inc": {"trigger_count": 1},
            },
        )
        return result.modified_count

    async def update_state(self, rule_id: str, state: dict) -> int:
        result = await self.collection.update_one(
            {"rule_id": rule_id},
            {
                "$set": {
                    "state": state,
                    "updated_at": datetime.utcnow(),
                }
            },
        )
        return result.modified_count

    async def disable_rule(self, user_id: str, rule_id: str) -> int:
        return await self.update_one(
            {"user_id": user_id, "rule_id": rule_id},
            {"is_active": False, "updated_at": datetime.utcnow()},
        )

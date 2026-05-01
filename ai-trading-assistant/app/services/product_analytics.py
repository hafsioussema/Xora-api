from __future__ import annotations

from datetime import datetime, timezone, timedelta
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo import ASCENDING


class ProductAnalyticsService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.events = db.trading_product_events

    async def ingest_event(self, event: dict[str, Any]) -> None:
        doc = {
            "timestamp": datetime.now(timezone.utc),
            **event,
        }
        await self.events.insert_one(doc)

    async def funnel(self, days: int = 30) -> dict[str, Any]:
        since = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
        tabs = ["hub", "decision", "backtest", "sandbox", "chat"]
        counts: dict[str, int] = {}
        prior_users: set[str] = set()
        for tab in tabs:
            query = {"event_name": "tab_view", "tab": tab, "timestamp": {"$gte": since}}
            users = await self.events.distinct("user_id", query)
            users = [str(u) for u in users if u]
            if tab == "hub":
                prior_users = set(users)
                counts[tab] = len(prior_users)
            else:
                step_users = set(users) & prior_users
                counts[tab] = len(step_users)
                prior_users = step_users
        return {"days": days, "funnel": counts}

    async def feature_adoption(self, days: int = 30) -> dict[str, Any]:
        since = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
        tabs = ["hub", "overview", "decision", "history", "backtest", "sandbox", "strategies", "chat"]
        items = []
        for tab in tabs:
            users = await self.events.distinct("user_id", {"event_name": "tab_view", "tab": tab, "timestamp": {"$gte": since}})
            items.append({"tab": tab, "active_users": len([u for u in users if u])})
        return {"days": days, "items": items}

    async def retention_cohorts(self, days: int = 30) -> dict[str, Any]:
        since = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
        rows = await self.events.find(
            {"timestamp": {"$gte": since}},
            projection={"_id": 0, "user_id": 1, "timestamp": 1},
            sort=[("timestamp", ASCENDING)],
        ).to_list(length=20000)
        first_seen: dict[str, datetime] = {}
        active_days: dict[str, set[str]] = {}
        for row in rows:
            uid = str(row.get("user_id") or "").strip()
            ts = row.get("timestamp")
            if not uid or not isinstance(ts, datetime):
                continue
            first_seen.setdefault(uid, ts)
            active_days.setdefault(uid, set()).add(ts.strftime("%Y-%m-%d"))
        cohorts: dict[str, dict[str, int]] = {}
        for uid, started in first_seen.items():
            cohort = started.strftime("%Y-%m-%d")
            cohorts.setdefault(cohort, {"size": 0, "d1": 0, "d7": 0, "d30": 0})
            cohorts[cohort]["size"] += 1
            days_set = active_days.get(uid, set())
            for offset, key in ((1, "d1"), (7, "d7"), (30, "d30")):
                if (started + timedelta(days=offset)).strftime("%Y-%m-%d") in days_set:
                    cohorts[cohort][key] += 1
        return {"days": days, "cohorts": cohorts}

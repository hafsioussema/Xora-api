"""
Social Trading repository — MongoDB operations for trader profiles,
follow relations, AI-verified signals, and copy trades.
"""
import structlog
from datetime import datetime, timezone
from typing import Optional

from pymongo import DESCENDING

from app.repositories.base import BaseRepository

logger = structlog.get_logger(__name__)


class TraderProfileRepository(BaseRepository):
    collection_name = "trader_profiles"

    async def get_by_user_id(self, user_id: str) -> dict | None:
        return await self.find_one({"user_id": user_id})

    async def upsert_profile(self, user_id: str, data: dict) -> str:
        data["user_id"] = user_id
        data["updated_at"] = datetime.now(timezone.utc)
        return await self.upsert_one({"user_id": user_id}, data)

    async def increment_follower_count(self, user_id: str, delta: int = 1) -> None:
        await self.collection.update_one(
            {"user_id": user_id},
            {"$inc": {"follower_count": delta}},
        )

    async def add_reward(self, user_id: str, amount: float) -> None:
        await self.collection.update_one(
            {"user_id": user_id},
            {"$inc": {"total_rewards_earned": amount}},
        )

    async def update_stats(self, user_id: str, stats: dict) -> None:
        await self.update_one(
            {"user_id": user_id},
            {"stats": stats, "updated_at": datetime.now(timezone.utc)},
        )

    async def get_leaderboard(
        self,
        sort_by: str = "stats.sharpe_ratio",
        limit: int = 20,
    ) -> list[dict]:
        return await self.find_many(
            {"is_public": True},
            sort=[(sort_by, DESCENDING)],
            limit=limit,
        )


class FollowRelationRepository(BaseRepository):
    collection_name = "follow_relations"

    async def follow(self, follower_id: str, trader_id: str) -> str:
        doc = {
            "follower_id": follower_id,
            "trader_id": trader_id,
            "copy_enabled": False,
            "copy_settings": {"max_trade_size": 1000.0, "min_ai_score": 0.5, "symbols_filter": []},
            "created_at": datetime.now(timezone.utc),
        }
        return await self.upsert_one(
            {"follower_id": follower_id, "trader_id": trader_id}, doc
        )

    async def unfollow(self, follower_id: str, trader_id: str) -> int:
        return await self.delete_one(
            {"follower_id": follower_id, "trader_id": trader_id}
        )

    async def get_relation(self, follower_id: str, trader_id: str) -> dict | None:
        return await self.find_one(
            {"follower_id": follower_id, "trader_id": trader_id}
        )

    async def update_copy_settings(
        self, follower_id: str, trader_id: str, copy_enabled: bool, settings: dict
    ) -> int:
        return await self.update_one(
            {"follower_id": follower_id, "trader_id": trader_id},
            {"copy_enabled": copy_enabled, "copy_settings": settings},
        )

    async def get_following(self, follower_id: str, limit: int = 50) -> list[dict]:
        return await self.find_many({"follower_id": follower_id}, limit=limit)

    async def get_followers(self, trader_id: str, limit: int = 100) -> list[dict]:
        return await self.find_many({"trader_id": trader_id}, limit=limit)

    async def get_copy_followers(self, trader_id: str) -> list[dict]:
        """Get followers with copy-trading enabled."""
        return await self.find_many(
            {"trader_id": trader_id, "copy_enabled": True}, limit=500
        )


class SocialSignalRepository(BaseRepository):
    collection_name = "social_signals"

    async def create_signal(self, signal: dict) -> str:
        return await self.insert_one(signal)

    async def get_signal(self, signal_id: str) -> dict | None:
        return await self.find_one({"signal_id": signal_id})

    async def close_signal(self, signal_id: str, exit_price: float, pnl: float) -> int:
        return await self.update_one(
            {"signal_id": signal_id},
            {
                "status": "closed",
                "exit_price": exit_price,
                "pnl": pnl,
                "closed_at": datetime.now(timezone.utc),
            },
        )

    async def get_trader_signals(
        self, trader_id: str, status: Optional[str] = None, limit: int = 50
    ) -> list[dict]:
        query: dict = {"trader_id": trader_id}
        if status:
            query["status"] = status
        return await self.find_many(
            query, sort=[("published_at", DESCENDING)], limit=limit
        )

    async def get_closed_signals(self, trader_id: str) -> list[dict]:
        return await self.find_many(
            {"trader_id": trader_id, "status": "closed"},
            sort=[("closed_at", DESCENDING)],
            limit=500,
        )

    async def get_feed(self, limit: int = 30) -> list[dict]:
        """Public feed of AI-verified signals."""
        return await self.find_many(
            {"ai_verdict": {"$in": ["confirmed", "caution"]}},
            sort=[("published_at", DESCENDING)],
            limit=limit,
        )


class CopyTradeRepository(BaseRepository):
    collection_name = "copy_trades"

    async def create_copy(self, copy_doc: dict) -> str:
        return await self.insert_one(copy_doc)

    async def get_open_copies(self, signal_id: str) -> list[dict]:
        return await self.find_many({"signal_id": signal_id, "status": "open"}, limit=500)

    async def close_copy(self, copy_id: str, data: dict) -> int:
        return await self.update_one({"copy_id": copy_id}, data)

    async def get_follower_history(self, follower_id: str, limit: int = 50) -> list[dict]:
        return await self.find_many(
            {"follower_id": follower_id},
            sort=[("executed_at", DESCENDING)],
            limit=limit,
        )

    async def get_publisher_rewards(self, trader_id: str, limit: int = 50) -> list[dict]:
        return await self.find_many(
            {"trader_id": trader_id, "pctt_fee_publisher": {"$gt": 0}},
            sort=[("closed_at", DESCENDING)],
            limit=limit,
        )

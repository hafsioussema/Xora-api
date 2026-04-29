from datetime import datetime, timezone
from typing import List, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import ValidationError

from app.models.user_memory import SessionSummary, UserPreferences


class UserMemoryRepository:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.user_preferences = db.user_preferences
        self.session_summaries = db.session_summaries

    async def get_user_profile(self, user_id: str) -> UserPreferences:
        profile = await self.user_preferences.find_one({"user_id": user_id})
        if profile:
            profile.pop("_id", None)
            try:
                return UserPreferences(**profile)
            except ValidationError:
                # Graceful fallback for legacy/incomplete profile docs.
                return UserPreferences(user_id=user_id)
        return UserPreferences(user_id=user_id)

    async def save_user_profile(self, profile: UserPreferences) -> None:
        payload = profile.model_dump()
        await self.user_preferences.update_one(
            {"user_id": profile.user_id},
            {"$set": payload},
            upsert=True,
        )

    async def get_cross_session_summary(self, user_id: str) -> Optional[SessionSummary]:
        summary = await self.session_summaries.find_one({"user_id": user_id})
        if not summary:
            return None
        summary.pop("_id", None)
        summary.setdefault("updated_at", datetime.now(timezone.utc))
        summary.setdefault("key_topics", [])
        summary.setdefault("user_history", {})
        if "summary" not in summary:
            return None
        try:
            return SessionSummary(**summary)
        except ValidationError:
            return None

    async def create_session_summary(
        self,
        user_id: str,
        summary_text: str,
        topics: List[str],
        user_history: Optional[dict] = None,
    ) -> None:
        await self.session_summaries.update_one(
            {"user_id": user_id},
            {
                "$set": {
                    "user_id": user_id,
                    "summary": summary_text,
                    "key_topics": topics,
                    "user_history": user_history or {},
                    "updated_at": datetime.now(timezone.utc),
                }
            },
            upsert=True,
        )

    # ── Convenience aliases used by ChatOrchestrator ─────────

    async def get_or_create_profile(self, user_id: str) -> UserPreferences:
        """Alias for get_user_profile (already returns a default)."""
        return await self.get_user_profile(user_id)

    async def get_relevant_cross_session_context(
        self, user_id: str, message: str
    ) -> str:
        """Return cross-session summary text for context enrichment."""
        summary = await self.get_cross_session_summary(user_id)
        if summary is None:
            return ""
        return summary.summary


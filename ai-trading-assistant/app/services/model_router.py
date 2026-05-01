from __future__ import annotations

from app.config import settings
from app.models.user_memory import UserPreferences
from app.services.intent_classifier import UserIntent


class ModelRouter:
    """Route to the configured Gemini model.

    Uses `settings.gemini_model` as the single source of truth.
    """

    async def route(
        self,
        intent: UserIntent,
        user_preferences: UserPreferences,
        *,
        budget_throttle_level: str = "none",
    ) -> str:
        if budget_throttle_level == "soft":
            return settings.gemini_fallback_model or settings.gemini_model
        return settings.gemini_model

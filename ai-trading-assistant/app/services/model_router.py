from __future__ import annotations

from app.config import settings
from app.models.user_memory import UserPreferences
from app.services.intent_classifier import UserIntent


class ModelRouter:
    """Route to the configured Ollama model.

    Uses `settings.ollama_model` as the single source of truth.
    Previously this had hardcoded model names which could fail if not pulled.
    """

    async def route(self, intent: UserIntent, user_preferences: UserPreferences) -> str:
        # Always use the configured model — avoids "model not found" errors.
        return settings.ollama_model

"""
Chat history repository.
Stores user/assistant turns so frontend can load previous chats.
"""
from datetime import datetime, timezone
from typing import Any

from app.repositories.base import BaseRepository


class ChatHistoryRepository(BaseRepository):
    collection_name = "chat_history"

    async def save_turn(
        self,
        user_id: str,
        user_message: str,
        assistant_response: str,
        engine: str | None = None,
        tool: str | None = None,
        tool_output: dict[str, Any] | None = None,
        thought: str | None = None,
        confidence: float | None = None,
        sources: list[str] | None = None,
        has_data: bool | None = None,
    ) -> str:
        doc = {
            "user_id": user_id,
            "timestamp": datetime.now(timezone.utc),
            "user_message": user_message,
            "assistant_response": assistant_response,
            "engine": engine or "unknown",
            "tool": tool or "none",
            "tool_output": tool_output,
            "thought": thought,
            "confidence": confidence,
            "sources": sources or [],
            "has_data": bool(has_data) if has_data is not None else False,
        }
        return await self.insert_one(doc)

    async def get_history(self, user_id: str, limit: int = 50) -> list[dict]:
        docs = await self.find_many(
            {"user_id": user_id},
            sort=[("timestamp", -1)],
            limit=limit,
        )
        docs.reverse()
        return docs

    async def clear_history(self, user_id: str) -> int:
        return await self.delete_many({"user_id": user_id})

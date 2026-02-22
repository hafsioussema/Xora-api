"""
Chat history repository.
Stores user/assistant turns so frontend can load previous chats.
"""
from datetime import datetime, timezone
from typing import Any
from bson import ObjectId
from bson.errors import InvalidId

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
        source_details: list[dict[str, Any]] | None = None,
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
            "source_details": source_details or [],
            "has_data": bool(has_data) if has_data is not None else False,
        }
        return await self.insert_one(doc)

    async def create_pending_stream_turn(
        self,
        user_id: str,
        user_message: str,
    ) -> str:
        doc = {
            "user_id": user_id,
            "timestamp": datetime.now(timezone.utc),
            "user_message": user_message,
            "assistant_response": "",
            "engine": "unknown",
            "tool": "none",
            "tool_output": None,
            "thought": None,
            "confidence": None,
            "sources": [],
            "source_details": [],
            "has_data": False,
            "is_stream_response": True,
            "is_incomplete": True,
            "status": "pending",
        }
        return await self.insert_one(doc)

    async def finalize_stream_turn(
        self,
        turn_id: str,
        assistant_response: str,
        engine: str | None = None,
        tool: str | None = None,
        tool_output: dict[str, Any] | None = None,
        thought: str | None = None,
        confidence: float | None = None,
        sources: list[str] | None = None,
        source_details: list[dict[str, Any]] | None = None,
        has_data: bool | None = None,
        is_incomplete: bool = False,
        status: str = "completed",
        error: str | None = None,
    ) -> int:
        try:
            oid = ObjectId(turn_id)
        except (InvalidId, TypeError):
            return 0

        update_doc: dict[str, Any] = {
            "assistant_response": assistant_response,
            "engine": engine or "unknown",
            "tool": tool or "none",
            "tool_output": tool_output,
            "thought": thought,
            "confidence": confidence,
            "sources": sources or [],
            "source_details": source_details or [],
            "has_data": bool(has_data) if has_data is not None else False,
            "is_stream_response": True,
            "is_incomplete": bool(is_incomplete),
            "status": status,
            "updated_at": datetime.now(timezone.utc),
        }
        if error:
            update_doc["stream_error"] = error

        result = await self.collection.update_one({"_id": oid}, {"$set": update_doc})
        return result.modified_count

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

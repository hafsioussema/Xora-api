"""
Shared persistence service for chat endpoints.
Ensures /chat/message and /chat/stream use consistent history writes.
"""
from __future__ import annotations

from typing import Any

from app.repositories.chat_history_repo import ChatHistoryRepository


class MessagePersistenceService:
    def __init__(self, history_repo: ChatHistoryRepository):
        self.history_repo = history_repo

    async def persist_message_turn(
        self,
        user_id: str,
        user_message: str,
        result: dict[str, Any],
    ) -> str:
        return await self.history_repo.save_turn(
            user_id=user_id,
            user_message=user_message,
            assistant_response=result.get("response", ""),
            engine=result.get("engine"),
            tool=result.get("tool"),
            tool_output=result.get("tool_output"),
            thought=result.get("thought"),
            confidence=result.get("confidence"),
            sources=result.get("sources"),
            source_details=result.get("source_details"),
            has_data=result.get("has_data"),
        )

    async def start_stream_turn(self, user_id: str, user_message: str) -> str:
        return await self.history_repo.create_pending_stream_turn(
            user_id=user_id,
            user_message=user_message,
        )

    async def finalize_stream_turn(
        self,
        turn_id: str,
        result: dict[str, Any],
        assistant_response: str,
        *,
        is_incomplete: bool = False,
        status: str = "completed",
        error: str | None = None,
    ) -> int:
        return await self.history_repo.finalize_stream_turn(
            turn_id=turn_id,
            assistant_response=assistant_response,
            engine=result.get("engine"),
            tool=result.get("tool"),
            tool_output=result.get("tool_output"),
            thought=result.get("thought"),
            confidence=result.get("confidence"),
            sources=result.get("sources"),
            source_details=result.get("source_details"),
            has_data=result.get("has_data"),
            is_incomplete=is_incomplete,
            status=status,
            error=error,
        )


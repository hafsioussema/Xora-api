import re
from uuid import uuid4
from datetime import datetime, timezone
from typing import Any

from .utils import ChatAgentUtilsMixin


class ChatAgentStateManagerMixin:
    """Manages chat session persistence and MongoDB operations."""

    async def _get_session_messages(
        self,
        user_id: str,
        session_id: str,
        *,
        limit: int = 200,
        before: datetime | None = None,
    ) -> list[dict]:
        safe_limit = max(1, min(limit, 500))
        query: dict[str, Any] = {"user_id": user_id, "session_id": session_id}
        if before is not None:
            query["timestamp"] = {"$lt": before}
        cursor = self.chat_history.find(query).sort([("timestamp", -1), ("_id", -1)]).limit(safe_limit)
        docs = await cursor.to_list(length=safe_limit)
        docs.reverse()
        out: list[dict] = []
        for doc in docs:
            doc.pop("_id", None)
            out.append(doc)
        return out

    async def _sync_session_metadata(self, user_id: str, session_id: str) -> None:
        query = {"user_id": user_id, "session_id": session_id}
        count = await self.chat_history.count_documents(query)
        latest = await self.chat_history.find(query).sort([("timestamp", -1), ("_id", -1)]).limit(1).to_list(1)
        latest_doc = latest[0] if latest else None
        latest_content = (latest_doc or {}).get("content", "")
        latest_ts = (latest_doc or {}).get("timestamp")
        await self.chat_sessions.update_one(
            query,
            {
                "$set": {
                    "message_count": int(count),
                    "preview": self._sanitize_preview(latest_content),
                    "last_message": latest_content or "",
                    "updated_at": self._coerce_timestamp(latest_ts),
                },
                "$unset": {"messages": ""},
            },
            upsert=False,
        )

    async def _migrate_embedded_messages_if_needed(self, user_id: str, session_id: str, session: dict) -> None:
        embedded = session.get("messages", []) if isinstance(session, dict) else []
        if not isinstance(embedded, list) or not embedded:
            return

        for msg in embedded:
            if not isinstance(msg, dict):
                continue
            message_id = str(msg.get("id") or uuid4())
            payload: dict[str, Any] = {
                "user_id": user_id,
                "session_id": session_id,
                "id": message_id,
                "role": msg.get("role", "assistant"),
                "content": str(msg.get("content", "")),
                "timestamp": self._coerce_timestamp(msg.get("timestamp")),
                "engine": msg.get("engine"),
                "confidence": msg.get("confidence"),
                "sources": msg.get("sources", []),
                "tool": msg.get("tool"),
                "tool_output": msg.get("tool_output"),
                "thought": msg.get("thought"),
                "source_details": msg.get("source_details", []),
                "edited": bool(msg.get("edited", False)),
                "edited_at": msg.get("edited_at"),
            }
            await self.chat_history.update_one(
                {"user_id": user_id, "session_id": session_id, "id": message_id},
                {"$setOnInsert": payload},
                upsert=True,
            )

        await self._sync_session_metadata(user_id, session_id)

    async def _load_conversation(
        self,
        user_id: str,
        session_id: str,
        *,
        limit: int = 10,
        before: datetime | None = None,
    ) -> dict:
        session = await self.chat_sessions.find_one({"user_id": user_id, "session_id": session_id}, {"_id": 0})
        if not session:
            session = {"user_id": user_id, "session_id": session_id, "intent_history": []}

        messages = await self._get_session_messages(user_id, session_id, limit=limit, before=before)
        if not messages and isinstance(session.get("messages"), list) and session.get("messages"):
            await self._migrate_embedded_messages_if_needed(user_id, session_id, session)
            messages = await self._get_session_messages(user_id, session_id, limit=limit, before=before)

        merged = dict(session)
        merged["messages"] = messages
        return merged

    async def _save_message(self, user_id: str, session_id: str, message: dict) -> None:
        await self._ensure_session_exists(user_id, session_id)
        session = await self.chat_sessions.find_one(
            {"user_id": user_id, "session_id": session_id},
            {"messages": 1},
        )
        if isinstance((session or {}).get("messages"), list) and (session or {}).get("messages"):
            await self._migrate_embedded_messages_if_needed(user_id, session_id, session or {})
        ts = self._coerce_timestamp(message.get("timestamp"))
        content = str(message.get("content", ""))
        guard = getattr(self, "compliance_guard", None)
        if guard is not None:
            content = guard.scrub_text(content)
        payload = {
            "user_id": user_id,
            "session_id": session_id,
            "id": str(message.get("id") or uuid4()),
            "role": str(message.get("role") or "assistant"),
            "content": content,
            "timestamp": ts,
            "engine": message.get("engine"),
            "confidence": message.get("confidence"),
            "sources": message.get("sources", []),
            "tool": message.get("tool"),
            "tool_output": message.get("tool_output"),
            "thought": message.get("thought"),
            "source_details": message.get("source_details", []),
            "edited": bool(message.get("edited", False)),
            "edited_at": message.get("edited_at"),
        }
        if guard is not None:
            payload["compliance"] = guard.classify_payload(payload)
        await self.chat_history.insert_one(payload)
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {
                "$set": {
                    "updated_at": ts,
                    "preview": self._sanitize_preview(content),
                    "last_message": content,
                },
                "$inc": {"message_count": 1},
                "$unset": {"messages": ""},
            },
            upsert=False,
        )

    async def _auto_title_if_needed(self, user_id: str, session_id: str, message: str) -> None:
        session = await self.chat_sessions.find_one(
            {"user_id": user_id, "session_id": session_id},
            {"title": 1},
        )
        current_title = (session or {}).get("title", "").strip()
        if current_title and current_title.lower() != "new chat":
            return
        title = self._generate_session_title(message)
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"title": title, "updated_at": datetime.now(timezone.utc)}},
            upsert=False,
        )

    @staticmethod
    def _generate_session_title(message: str) -> str:
        cleaned = re.sub(r"\s+", " ", (message or "").strip())
        if not cleaned:
            return "New chat"
        return cleaned[:60]

    async def list_sessions(self, user_id: str) -> list[dict]:
        sessions = await self.chat_sessions.find({"user_id": user_id}).to_list(200)
        def _updated_ts(session: dict) -> float:
            value = session.get("updated_at")
            if isinstance(value, datetime):
                return value.timestamp()
            return 0.0

        sessions.sort(
            key=lambda s: (
                0 if s.get("pinned") else 1,
                -_updated_ts(s),
            )
        )
        sessions = sessions[:50]
        out: list[dict] = []
        for s in sessions:
            title = s.get("title")
            preview = s.get("preview") or s.get("last_message") or ""
            message_count = int(s.get("message_count") or 0)
            if not preview and isinstance(s.get("messages"), list) and s.get("messages"):
                preview = s["messages"][-1].get("content", "")
            if message_count == 0 and isinstance(s.get("messages"), list) and s.get("messages"):
                message_count = len(s["messages"])
            out.append(
                {
                    "session_id": s.get("session_id"),
                    "title": title or "New chat",
                    "updated_at": s.get("updated_at"),
                    "preview": self._sanitize_preview(preview),
                    "message_count": message_count,
                    "pinned": bool(s.get("pinned", False)),
                    "summary": s.get("summary"),
                }
            )
        return out

    async def get_session(
        self,
        user_id: str,
        session_id: str,
        *,
        limit: int = 200,
        before: datetime | None = None,
    ) -> dict:
        session = await self._load_conversation(user_id, session_id, limit=limit, before=before)
        messages = session.get("messages", [])
        base_query: dict[str, Any] = {"user_id": user_id, "session_id": session_id}
        total_count = await self.chat_history.count_documents(base_query)
        page_query = dict(base_query)
        if before is not None:
            page_query["timestamp"] = {"$lt": before}
        page_total = await self.chat_history.count_documents(page_query)
        return {
            "user_id": user_id,
            "session_id": session_id,
            "title": session.get("title") or "New chat",
            "updated_at": session.get("updated_at"),
            "pinned": bool(session.get("pinned", False)),
            "summary": session.get("summary"),
            "intent_history": session.get("intent_history", []),
            "message_count": total_count,
            "has_more": page_total > len(messages),
            "limit": max(1, min(limit, 500)),
            "before": before.isoformat() if before else None,
            "messages": messages,
        }

    async def create_session(self, user_id: str, title: str | None = None) -> dict:
        session_id = str(uuid4())
        now = datetime.now(timezone.utc)
        doc = {
            "user_id": user_id,
            "session_id": session_id,
            "title": (title or "New chat").strip()[:80],
            "preview": "",
            "last_message": "",
            "message_count": 0,
            "pinned": False,
            "summary": None,
            "intent_history": [],
            "created_at": now,
            "updated_at": now,
        }
        await self.chat_sessions.insert_one(doc)
        return {
            "user_id": user_id,
            "session_id": session_id,
            "title": doc["title"],
            "updated_at": now,
            "pinned": False,
        }

    async def rename_session(self, user_id: str, session_id: str, title: str) -> bool:
        result = await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"title": title.strip()[:80], "updated_at": datetime.now(timezone.utc)}},
        )
        return result.matched_count > 0

    async def delete_session(self, user_id: str, session_id: str) -> bool:
        result = await self.chat_sessions.delete_one({"user_id": user_id, "session_id": session_id})
        await self.chat_history.delete_many({"user_id": user_id, "session_id": session_id})
        return result.deleted_count > 0

    async def set_session_pinned(self, user_id: str, session_id: str, pinned: bool) -> bool:
        result = await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"pinned": bool(pinned), "updated_at": datetime.now(timezone.utc)}},
        )
        return result.matched_count > 0

    async def delete_message(self, user_id: str, session_id: str, message_id: str) -> bool:
        result = await self.chat_history.delete_one(
            {"user_id": user_id, "session_id": session_id, "id": message_id}
        )
        if result.deleted_count == 0:
            return False
        await self._sync_session_metadata(user_id, session_id)
        return True

    async def update_message(self, user_id: str, session_id: str, message_id: str, content: str) -> bool:
        now = datetime.now(timezone.utc)
        result = await self.chat_history.update_one(
            {"user_id": user_id, "session_id": session_id, "id": message_id},
            {
                "$set": {
                    "content": content,
                    "edited": True,
                    "edited_at": now.isoformat(),
                    "updated_at": now,
                }
            },
        )
        if result.matched_count == 0:
            return False
        await self._sync_session_metadata(user_id, session_id)
        return True

    async def get_history(
        self,
        user_id: str,
        *,
        limit: int = 50,
        session_id: str | None = None,
        before: datetime | None = None,
    ) -> list[dict]:
        safe_limit = max(1, min(limit, 500))
        query: dict[str, Any] = {"user_id": user_id}
        if session_id:
            query["session_id"] = session_id
        if before is not None:
            query["timestamp"] = {"$lt": before}
        cursor = self.chat_history.find(query).sort([("timestamp", -1), ("_id", -1)]).limit(safe_limit)
        docs = await cursor.to_list(length=safe_limit)
        docs.reverse()
        out: list[dict] = []
        for doc in docs:
            doc.pop("_id", None)
            out.append(doc)
        return out

    async def clear_history(self, user_id: str, *, session_id: str | None = None) -> int:
        query: dict[str, Any] = {"user_id": user_id}
        if session_id:
            query["session_id"] = session_id

        result = await self.chat_history.delete_many(query)
        deleted = int(result.deleted_count)

        now = datetime.now(timezone.utc)
        if session_id:
            await self.chat_sessions.update_one(
                {"user_id": user_id, "session_id": session_id},
                {
                    "$set": {
                        "preview": "",
                        "last_message": "",
                        "message_count": 0,
                        "updated_at": now,
                    },
                    "$unset": {"messages": ""},
                },
                upsert=False,
            )
        else:
            await self.chat_sessions.update_many(
                {"user_id": user_id},
                {
                    "$set": {
                        "preview": "",
                        "last_message": "",
                        "message_count": 0,
                        "updated_at": now,
                    },
                    "$unset": {"messages": ""},
                },
            )
        return deleted

    async def _save_intent_to_session(self, user_id: str, session_id: str, intent: str) -> None:
        await self._ensure_session_exists(user_id, session_id)
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {
                "$push": {"intent_history": intent},
                "$set": {"updated_at": datetime.now(timezone.utc)},
            },
            upsert=False,
        )

    async def _ensure_session_exists(self, user_id: str, session_id: str) -> None:
        """Create a fully initialized chat session document if missing."""
        existing = await self.chat_sessions.find_one(
            {"user_id": user_id, "session_id": session_id},
            {"_id": 1},
        )
        if existing:
            return

        now = datetime.now(timezone.utc)
        default_title = f"Chat {now.strftime('%Y-%m-%d %H:%M')}"
        doc = {
            "user_id": user_id,
            "session_id": session_id,
            "title": default_title,
            "preview": "",
            "last_message": "",
            "message_count": 0,
            "intent_history": [],
            "summary": None,
            "pinned": False,
            "is_archived": False,
            "created_at": now,
            "updated_at": now,
        }
        try:
            await self.chat_sessions.insert_one(doc)
        except Exception:
            # Concurrent request already created it.
            return

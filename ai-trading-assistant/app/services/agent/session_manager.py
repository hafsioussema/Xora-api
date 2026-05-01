from datetime import datetime, timezone
from uuid import uuid4
from typing import Any, Dict, List, Optional
from motor.motor_asyncio import AsyncIOMotorDatabase
from pymongo.errors import DuplicateKeyError

class SessionManager:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.chat_sessions = db.chat_sessions
        self.chat_history = db.chat_history

    async def list_sessions(self, user_id: str) -> List[Dict]:
        cursor = self.chat_sessions.find({"user_id": user_id}).sort("updated_at", -1)
        docs = await cursor.to_list(length=100)
        for doc in docs:
            doc.pop("_id", None)
            if "messages" in doc:
                del doc["messages"]
        return docs

    async def get_session(
        self,
        user_id: str,
        session_id: str,
        limit: int = 200,
        before: datetime | None = None,
    ) -> Dict | None:
        doc = await self.chat_sessions.find_one(
            {"user_id": user_id, "session_id": session_id},
            {"_id": 0, "messages": 0}
        )
        if not doc:
            return None

        messages = await self.get_history(
            user_id, session_id=session_id, limit=limit, before=before
        )
        return {
            "session": doc,
            "count": len(messages),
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

    async def _sync_session_metadata(self, user_id: str, session_id: str) -> None:
        last_msg = await self.chat_history.find_one(
            {"user_id": user_id, "session_id": session_id},
            sort=[("timestamp", -1)]
        )
        count = await self.chat_history.count_documents({"user_id": user_id, "session_id": session_id})

        update_fields: dict = {
            "message_count": count,
            "updated_at": datetime.now(timezone.utc),
        }
        if last_msg:
            content = last_msg.get("content", "")
            update_fields["last_message"] = content
            update_fields["preview"] = content[:100] + ("..." if len(content) > 100 else "")
        else:
            update_fields["last_message"] = ""
            update_fields["preview"] = ""

        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": update_fields}
        )

    async def save_message(self, user_id: str, session_id: str, message: dict) -> None:
        """Save a message to history and update session metadata."""
        await self._ensure_session_exists(user_id, session_id)
        msg_doc = dict(message)
        msg_doc["user_id"] = user_id
        msg_doc["session_id"] = session_id
        msg_doc["id"] = str(uuid4())
        msg_doc["timestamp"] = datetime.now(timezone.utc)
        
        await self.chat_history.insert_one(msg_doc)
        await self._sync_session_metadata(user_id, session_id)

    async def _ensure_session_exists(self, user_id: str, session_id: str) -> None:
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
        except DuplicateKeyError:
            pass

    async def save_intent_to_session(self, user_id: str, session_id: str, intent: str) -> None:
        await self._ensure_session_exists(user_id, session_id)
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {
                "$push": {"intent_history": intent},
                "$set": {"updated_at": datetime.now(timezone.utc)},
            },
            upsert=False,
        )

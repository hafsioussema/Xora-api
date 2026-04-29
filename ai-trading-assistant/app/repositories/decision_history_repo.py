"""
Decision history repository — stores recommendation/audit records.
"""
import base64
import json
import hashlib
from datetime import datetime, timezone

from bson import ObjectId
from pymongo import DESCENDING

from app.repositories.base import BaseRepository


class DecisionHistoryRepository(BaseRepository):
    collection_name = "decision_history"

    async def create_entry(self, doc: dict) -> str:
        return await self.insert_one(doc)

    async def append_immutable_audit_record(
        self,
        *,
        signal_id: str,
        user_id: str,
        model_version: str,
        inputs: dict,
        output: dict,
        explanation: dict,
    ) -> str:
        prev = await self.db["decision_audit_trail"].find_one({}, sort=[("timestamp", -1)])
        prev_hash = (prev or {}).get("chain_hash")
        payload = {
            "signal_id": signal_id,
            "user_id": user_id,
            "model_version": model_version,
            "inputs": inputs,
            "output": output,
            "explanation": explanation,
            "timestamp": datetime.now(timezone.utc),
            "previous_hash": prev_hash,
        }
        payload["chain_hash"] = hashlib.sha256(f"{prev_hash or ''}|{payload}".encode("utf-8")).hexdigest()
        result = await self.db["decision_audit_trail"].insert_one(payload)
        return str(result.inserted_id)

    async def get_latest_for_user(
        self,
        user_id: str,
        limit: int = 50,
        symbol: str | None = None,
        timeframe: str | None = None,
        cursor: str | None = None,
    ) -> dict:
        query: dict = {"user_id": user_id}
        if symbol:
            query["recommendation.symbol"] = symbol
        if timeframe:
            query["recommendation.timeframe"] = timeframe
        if cursor:
            cursor_object_id = self._decode_cursor(cursor)
            query["_id"] = {"$lt": cursor_object_id}

        cursor_obj = self.collection.find(query).sort([("_id", DESCENDING)]).limit(limit + 1)
        rows = await cursor_obj.to_list(length=limit + 1)

        has_more = len(rows) > limit
        page_rows = rows[:limit]
        next_cursor = self._encode_cursor(page_rows[-1]["_id"]) if has_more and page_rows else None

        items: list[dict] = []
        for row in page_rows:
            row.pop("_id", None)
            items.append(row)

        return {
            "items": items,
            "next_cursor": next_cursor,
            "has_more": has_more,
        }

    @staticmethod
    def _encode_cursor(object_id: ObjectId) -> str:
        payload = {"_id": str(object_id)}
        return base64.urlsafe_b64encode(json.dumps(payload).encode("utf-8")).decode("utf-8")

    @staticmethod
    def _decode_cursor(cursor: str) -> ObjectId:
        try:
            payload = json.loads(base64.urlsafe_b64decode(cursor.encode("utf-8")).decode("utf-8"))
            raw_id = payload.get("_id")
            if not raw_id or not ObjectId.is_valid(raw_id):
                raise ValueError("Invalid cursor id")
            return ObjectId(raw_id)
        except Exception as exc:
            raise ValueError("Invalid cursor format") from exc

    async def get_by_signal_id(self, signal_id: str, user_id: str) -> dict | None:
        return await self.find_one(
            {
                "user_id": user_id,
                "recommendation.signal_id": signal_id,
            }
        )

    async def update_outcome(
        self,
        signal_id: str,
        user_id: str,
        outcome: str,
        user_action: str | None = None,
    ) -> int:
        update: dict = {
            "outcome": outcome,
            "updated_at": datetime.now(timezone.utc),
        }
        if user_action:
            update["user_action"] = user_action

        return await self.update_one(
            {
                "user_id": user_id,
                "recommendation.signal_id": signal_id,
            },
            update,
        )

    async def get_signal_quality_report(
        self,
        user_id: str,
        symbol: str | None = None,
        timeframe: str | None = None,
    ) -> list[dict]:
        match_query: dict = {"user_id": user_id}
        if symbol:
            match_query["recommendation.symbol"] = symbol
        if timeframe:
            match_query["recommendation.timeframe"] = timeframe

        pipeline = [
            {"$match": match_query},
            {
                "$group": {
                    "_id": "$recommendation.action",
                    "total": {"$sum": 1},
                    "closed": {
                        "$sum": {
                            "$cond": [
                                {"$in": ["$outcome", ["profit", "loss", "neutral"]]},
                                1,
                                0,
                            ]
                        }
                    },
                    "pending": {
                        "$sum": {
                            "$cond": [{"$eq": ["$outcome", "pending"]}, 1, 0]
                        }
                    },
                    "wins": {
                        "$sum": {
                            "$cond": [{"$eq": ["$outcome", "profit"]}, 1, 0]
                        }
                    },
                    "losses": {
                        "$sum": {
                            "$cond": [{"$eq": ["$outcome", "loss"]}, 1, 0]
                        }
                    },
                    "neutral": {
                        "$sum": {
                            "$cond": [{"$eq": ["$outcome", "neutral"]}, 1, 0]
                        }
                    },
                    "avg_confidence": {"$avg": "$recommendation.confidence"},
                    "avg_position_size_pct": {"$avg": "$recommendation.position_size_pct"},
                }
            },
            {"$sort": {"total": -1, "_id": 1}},
        ]
        return await self.aggregate(pipeline)

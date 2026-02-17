"""
Base repository with reusable MongoDB CRUD helpers.
All concrete repositories inherit from this.
"""
from datetime import datetime
from typing import Any
from motor.motor_asyncio import AsyncIOMotorDatabase


class BaseRepository:
    """
    Generic async MongoDB repository.

    Subclasses set `collection_name` and inherit all CRUD helpers.
    """

    collection_name: str = ""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.collection = db[self.collection_name]

    # ── Create ───────────────────────────────────────────────
    async def insert_one(self, document: dict) -> str:
        result = await self.collection.insert_one(document)
        return str(result.inserted_id)

    async def insert_many(self, documents: list[dict]) -> list[str]:
        result = await self.collection.insert_many(documents, ordered=False)
        return [str(oid) for oid in result.inserted_ids]

    # ── Read ─────────────────────────────────────────────────
    async def find_one(self, query: dict) -> dict | None:
        return await self.collection.find_one(query, {"_id": 0})

    async def find_many(
        self,
        query: dict,
        sort: list[tuple[str, int]] | None = None,
        limit: int = 100,
        skip: int = 0,
    ) -> list[dict]:
        cursor = self.collection.find(query, {"_id": 0})
        if sort:
            cursor = cursor.sort(sort)
        cursor = cursor.skip(skip).limit(limit)
        return await cursor.to_list(length=limit)

    async def count(self, query: dict | None = None) -> int:
        return await self.collection.count_documents(query or {})

    # ── Update ───────────────────────────────────────────────
    async def update_one(self, query: dict, update: dict) -> int:
        result = await self.collection.update_one(query, {"$set": update})
        return result.modified_count

    async def upsert_one(self, query: dict, document: dict) -> str:
        result = await self.collection.update_one(
            query, {"$set": document}, upsert=True
        )
        return str(result.upserted_id) if result.upserted_id else "updated"

    # ── Delete ───────────────────────────────────────────────
    async def delete_one(self, query: dict) -> int:
        result = await self.collection.delete_one(query)
        return result.deleted_count

    async def delete_many(self, query: dict) -> int:
        result = await self.collection.delete_many(query)
        return result.deleted_count

    # ── Aggregation ──────────────────────────────────────────
    async def aggregate(self, pipeline: list[dict]) -> list[dict]:
        cursor = self.collection.aggregate(pipeline)
        return await cursor.to_list(length=None)

    # ── Time-range helper ────────────────────────────────────
    @staticmethod
    def _build_time_filter(
        start: datetime | None = None,
        end: datetime | None = None,
    ) -> dict:
        """Build a MongoDB timestamp range filter."""
        ts_filter: dict[str, Any] = {}
        if start:
            ts_filter["$gte"] = start
        if end:
            ts_filter["$lte"] = end
        return {"timestamp": ts_filter} if ts_filter else {}

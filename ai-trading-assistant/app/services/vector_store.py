"""
Pinecone-backed vector store service.
Provides a compatibility interface used by existing RAG code.
"""
from __future__ import annotations

import asyncio
from typing import Any

import structlog

from app.services.pinecone_vector_service import PineconeVectorService

logger = structlog.get_logger(__name__)


DEFAULT_COLLECTIONS = [
    "predictions",
    "explanations",
    "risk_signals",
    "alerts",
    "historical_patterns",
    "market_data",
]


class _CollectionCompatibilityView:
    """Compatibility shim for legacy callers expecting collection objects."""

    def __init__(self, name: str):
        self.name = name

    def count(self) -> int:
        # Pinecone does not provide filtered per-collection counts cheaply here.
        return 0

    def get(
        self,
        where: dict[str, Any] | None = None,
        limit: int = 5,
        include: list[str] | None = None,
    ) -> dict[str, list[Any]]:
        # Metadata-only gets are not supported through this compatibility shim.
        _ = where, limit, include
        return {"ids": [], "documents": [], "metadatas": []}


class VectorStoreService:
    def __init__(self):
        self._pinecone = PineconeVectorService()
        self._ready = False
        self._ready_lock = asyncio.Lock()

    async def _ensure_ready(self) -> None:
        if self._ready:
            return
        async with self._ready_lock:
            if self._ready:
                return
            ok = await self._pinecone.initialize_index(dimension=384, force_reset=False)
            if not ok:
                raise RuntimeError("Failed to initialize Pinecone index")
            self._ready = True

    async def create_collection(self, name: str, metadata: dict[str, Any] | None = None):
        _ = metadata
        await self._ensure_ready()
        return _CollectionCompatibilityView(name)

    async def reset_collection(self, name: str, metadata: dict[str, Any] | None = None):
        _ = name, metadata
        await self._ensure_ready()
        # Pinecone indexes are shared; per-collection reset is not performed here.
        return _CollectionCompatibilityView(name)

    async def add_documents(self, collection_name: str, documents: list[dict[str, Any]]) -> None:
        if not documents:
            return

        await self._ensure_ready()

        vectors: list[tuple[str, list[float], dict[str, Any]]] = []
        for d in documents:
            doc_id = str(d.get("id", "")).strip()
            embedding = d.get("embedding")
            if not doc_id or not isinstance(embedding, list) or not embedding:
                continue

            metadata = dict(d.get("metadata", {}))
            metadata["_collection"] = collection_name
            if "content" not in metadata:
                metadata["content"] = str(d.get("document", ""))
            vectors.append((doc_id, embedding, metadata))

        if not vectors:
            return

        inserted = await self._pinecone.upsert(vectors)
        logger.info(
            "vector_store_operation",
            operation="insert",
            collection=collection_name,
            doc_count=inserted,
        )

    async def search(
        self,
        collection_name: str,
        query_vector: list[float],
        k: int = 5,
        where: dict[str, Any] | None = None,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        await self._ensure_ready()

        query_filter = dict(filters if filters is not None else (where or {}))
        query_filter["_collection"] = collection_name

        matches = await self._pinecone.query(
            vector=query_vector,
            top_k=k,
            filter_metadata=query_filter,
        )

        ids: list[str] = []
        documents: list[str] = []
        metadatas: list[dict[str, Any]] = []
        distances: list[float] = []

        for match in matches:
            metadata = dict(match.get("metadata", {}))
            score = float(match.get("score", 0.0) or 0.0)
            ids.append(str(match.get("id")))
            documents.append(str(metadata.get("content", "")))
            metadatas.append(metadata)
            distances.append(max(0.0, 1.0 - score))

        result = {
            "ids": [ids],
            "documents": [documents],
            "metadatas": [metadatas],
            "distances": [distances],
        }

        logger.info(
            "vector_store_operation",
            operation="search",
            collection=collection_name,
            doc_count=len(ids),
            k=k,
        )
        return result

    async def bootstrap_default_collections(self) -> None:
        await self._ensure_ready()
        # Pinecone does not require collection creation.

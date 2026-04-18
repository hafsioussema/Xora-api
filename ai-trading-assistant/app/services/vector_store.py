"""Pinecone-backed vector store service."""
from __future__ import annotations

import asyncio
from typing import Any

import structlog
from pinecone import Pinecone, ServerlessSpec

from app.config import settings


DEFAULT_COLLECTIONS = [
    "predictions",
    "explanations",
    "risk_signals",
    "alerts",
    "historical_patterns",
    "market_data",
]


class VectorStoreService:
    def __init__(self):
        self.api_key = settings.rag_pinecone_api_key
        self.index_name = settings.rag_pinecone_index_name
        self.namespace = settings.rag_pinecone_namespace or None
        self.dimension = 384  # all-MiniLM-L6-v2 embedding size
        if not self.api_key:
            raise RuntimeError("Pinecone API key is not configured")
        self.client = Pinecone(api_key=self.api_key)
        self.index = None

    async def create_collection(self, name: str, metadata: dict[str, Any] | None = None):
        """Compatibility no-op for legacy callers."""
        _ = metadata
        return _CollectionProxy(self, name)

    async def reset_collection(self, name: str, metadata: dict[str, Any] | None = None):
        """Delete all vectors in a logical collection."""
        _ = metadata
        await self._ensure_index()
        try:
            await asyncio.to_thread(
                self.index.delete,
                filter={"collection": {"$eq": name}},
                namespace=self.namespace,
            )
        except (Exception, ValueError, TypeError, KeyError) as exc:
            structlog.get_logger(__name__).warning("vector_store_reset_failed", collection=name, error=str(exc))
        return _CollectionProxy(self, name)

    async def add_documents(self, collection_name: str, documents: list[dict[str, Any]]) -> None:
        """
        Upsert documents into a collection.
        Expected item shape:
        {
          "id": "unique-id",
          "document": "text body",
          "embedding": [0.1, 0.2, ...],
          "metadata": {"symbol": "...", "timeframe": "...", "type": "...", "timestamp": "..."}
        }
        """
        if not documents:
            return

        await self._ensure_index()
        upsert_data = []
        for item in documents:
            meta = dict(item.get("metadata", {}))
            meta["collection"] = collection_name
            meta["_document"] = str(item.get("document", ""))
            upsert_data.append(
                {
                    "id": str(item["id"]),
                    "values": item.get("embedding") or [],
                    "metadata": meta,
                }
            )

        for i in range(0, len(upsert_data), 100):
            await asyncio.to_thread(
                self.index.upsert,
                vectors=upsert_data[i : i + 100],
                namespace=self.namespace,
            )

        structlog.get_logger(__name__).info(
            "vector_store_operation",
            operation="insert",
            collection=collection_name,
            doc_count=len(documents),
        )

    async def search(
        self,
        collection_name: str,
        query_vector: list[float],
        k: int = 5,
        where: dict[str, Any] | None = None,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Similarity search with normalized response shape."""
        await self._ensure_index()
        query_filter = filters if filters is not None else where
        pinecone_filter = self._normalize_filter(query_filter)
        pinecone_filter = {"$and": [{"collection": {"$eq": collection_name}}, pinecone_filter]} if pinecone_filter else {"collection": {"$eq": collection_name}}

        response = await asyncio.to_thread(
            self.index.query,
            vector=query_vector,
            top_k=k,
            namespace=self.namespace,
            filter=pinecone_filter,
            include_metadata=True,
        )

        matches = self._extract_matches(response)
        docs, metas, distances = [], [], []
        for m in matches:
            md = m.get("metadata", {}) or {}
            docs.append(str(md.get("_document", "")))
            metas.append({k: v for k, v in md.items() if k not in {"_document", "collection"}})
            distances.append(max(0.0, 1.0 - float(m.get("score", 0.0))))

        result = {"documents": [docs], "metadatas": [metas], "distances": [distances]}
        doc_count = len(docs)
        structlog.get_logger(__name__).info(
            "vector_store_operation",
            operation="search",
            collection=collection_name,
            doc_count=doc_count,
            k=k,
        )
        return result

    @staticmethod
    def _normalize_filter(query_filter: dict[str, Any] | None) -> dict[str, Any] | None:
        if not query_filter or not isinstance(query_filter, dict):
            return query_filter

        if any(str(k).startswith("$") for k in query_filter.keys()):
            return query_filter

        clauses: list[dict[str, Any]] = []
        for key, value in query_filter.items():
            if isinstance(value, dict) and any(str(op).startswith("$") for op in value.keys()):
                clauses.append({key: value})
            else:
                clauses.append({key: {"$eq": value}})

        if len(clauses) == 1:
            return clauses[0]
        return {"$and": clauses}

    async def bootstrap_default_collections(self) -> None:
        await self._ensure_index()
        for name in DEFAULT_COLLECTIONS:
            await self.create_collection(name)

    async def search_by_metadata(self, collection_name: str, where: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
        await self._ensure_index()
        base = {"collection": {"$eq": collection_name}}
        normalized = self._normalize_filter(where)
        query_filter = {"$and": [base, normalized]} if normalized else base
        zero = [0.0] * self.dimension
        response = await asyncio.to_thread(
            self.index.query,
            vector=zero,
            top_k=limit,
            namespace=self.namespace,
            filter=query_filter,
            include_metadata=True,
        )
        items: list[dict[str, Any]] = []
        for m in self._extract_matches(response):
            md = m.get("metadata", {}) or {}
            items.append(
                {
                    "id": m.get("id"),
                    "document": str(md.get("_document", "")),
                    "metadata": {k: v for k, v in md.items() if k not in {"_document", "collection"}},
                }
            )
        return items

    async def _ensure_index(self) -> None:
        if self.index is not None:
            return
        existing = self.client.list_indexes()
        names = []
        if hasattr(existing, "names"):
            names = list(existing.names())
        elif hasattr(existing, "indexes"):
            names = [i.get("name") for i in existing.indexes]
        if self.index_name not in names:
            await asyncio.to_thread(
                self.client.create_index,
                name=self.index_name,
                dimension=self.dimension,
                metric="cosine",
                spec=ServerlessSpec(cloud="aws", region="us-east-1"),
            )
        self.index = self.client.Index(self.index_name)

    @staticmethod
    def _extract_matches(response: Any) -> list[dict[str, Any]]:
        if response is None:
            return []
        matches = []
        if isinstance(response, dict):
            matches = response.get("matches", []) or []
        elif hasattr(response, "matches"):
            matches = response.matches or []
        normalized = []
        for item in matches:
            if isinstance(item, dict):
                normalized.append(item)
            else:
                normalized.append(
                    {
                        "id": getattr(item, "id", None),
                        "score": getattr(item, "score", 0.0),
                        "metadata": getattr(item, "metadata", {}) or {},
                    }
                )
        return normalized


class _CollectionProxy:
    def __init__(self, service: VectorStoreService, name: str):
        self._service = service
        self._name = name

    async def get(self, where: dict[str, Any] | None = None, limit: int = 5, include: list[str] | None = None) -> dict[str, Any]:
        _ = include
        items = await self._service.search_by_metadata(self._name, where or {}, limit=limit)
        return {
            "ids": [i.get("id") for i in items],
            "documents": [i.get("document") for i in items],
            "metadatas": [i.get("metadata") for i in items],
        }

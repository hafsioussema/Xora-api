"""
ChromaDB vector store service.
Provides simple async wrappers for collection management, inserts, and search.
"""
from __future__ import annotations

from typing import Any

import structlog
from chromadb import Client, PersistentClient
from chromadb.config import Settings
try:
    from chromadb.errors import InvalidDimensionException
except Exception:  # pragma: no cover - compatibility fallback
    class InvalidDimensionException(Exception):
        pass


DEFAULT_COLLECTIONS = [
    "predictions",
    "explanations",
    "risk_signals",
    "alerts",
    "historical_patterns",
    "market_data",
]


class VectorStoreService:
    def __init__(self, persist_directory: str = "./chroma_data"):
        self.persist_directory = persist_directory
        try:
            # Requested legacy-style settings (works in some 0.4.x variants).
            self.client = Client(
                Settings(
                    chroma_db_impl="duckdb+parquet",
                    persist_directory=persist_directory,
                    anonymized_telemetry=False,
                )
            )
        except Exception:
            # Fallback for newer 0.4.x behavior requiring the new client API.
            self.client = PersistentClient(
                path=persist_directory,
                settings=Settings(anonymized_telemetry=False),
            )

    async def create_collection(self, name: str, metadata: dict[str, Any] | None = None):
        """Create (or return) a collection."""
        return self.client.get_or_create_collection(name=name, metadata=metadata)

    async def reset_collection(self, name: str, metadata: dict[str, Any] | None = None):
        """Drop and recreate a collection."""
        try:
            self.client.delete_collection(name=name)
        except Exception:
            pass
        return await self.create_collection(name=name, metadata=metadata)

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

        collection = await self.create_collection(collection_name)
        ids = [str(d["id"]) for d in documents]
        docs = [str(d.get("document", "")) for d in documents]
        embeddings = [d.get("embedding") for d in documents]
        metadatas = [d.get("metadata", {}) for d in documents]

        try:
            collection.upsert(
                ids=ids,
                documents=docs,
                embeddings=embeddings,
                metadatas=metadatas,
            )
        except InvalidDimensionException as exc:
            # Self-heal when an old collection uses a different embedding dimension.
            structlog.get_logger(__name__).warning(
                "vector_store_dimension_mismatch",
                collection=collection_name,
                error=str(exc),
            )
            collection = await self.reset_collection(collection_name)
            collection.upsert(
                ids=ids,
                documents=docs,
                embeddings=embeddings,
                metadatas=metadatas,
            )
        structlog.get_logger(__name__).info(
            "vector_store_operation",
            operation="insert",
            collection=collection_name,
            doc_count=len(documents),
        )

        # For duckdb+parquet backends in older Chroma versions.
        persist = getattr(self.client, "persist", None)
        if callable(persist):
            persist()

    async def search(
        self,
        collection_name: str,
        query_vector: list[float],
        k: int = 5,
        where: dict[str, Any] | None = None,
        filters: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Similarity search by embedding with optional metadata filter."""
        query_filter = filters if filters is not None else where
        query_filter = self._normalize_where_filter(query_filter)
        collection = await self.create_collection(collection_name)
        result = collection.query(
            query_embeddings=[query_vector],
            n_results=k,
            where=query_filter,
            include=["documents", "metadatas", "distances"],
        )
        doc_count = len(result.get("documents", [[]])[0]) if result.get("documents") else 0
        structlog.get_logger(__name__).info(
            "vector_store_operation",
            operation="search",
            collection=collection_name,
            doc_count=doc_count,
            k=k,
        )
        return result

    @staticmethod
    def _normalize_where_filter(query_filter: dict[str, Any] | None) -> dict[str, Any] | None:
        """
        Normalize plain metadata filters to Chroma's operator format.
        Example:
          {"symbol": "HBAR/USDT", "timeframe": "1h"}
        becomes:
          {"$and": [{"symbol": {"$eq": "HBAR/USDT"}}, {"timeframe": {"$eq": "1h"}}]}
        """
        if not query_filter or not isinstance(query_filter, dict):
            return query_filter

        # Already in operator form ($and/$or/etc).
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
        for name in DEFAULT_COLLECTIONS:
            await self.create_collection(name)

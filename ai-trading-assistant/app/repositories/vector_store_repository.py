"""
Repository wrapper for ChromaDB vector collections.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import structlog

from app.services.vector_store import VectorStoreService

logger = structlog.get_logger(__name__)


class VectorStoreRepository:
    def __init__(self, vector_store: VectorStoreService):
        self.vector_store = vector_store

    @staticmethod
    def _build_vector_doc(doc: dict[str, Any], doc_type: str) -> dict[str, Any]:
        now_iso = datetime.now(timezone.utc).isoformat()
        metadata = {
            "symbol": doc.get("symbol", "UNKNOWN"),
            "timeframe": doc.get("timeframe", "1h"),
            "type": doc_type,
            "timestamp": doc.get("timestamp", now_iso),
        }
        metadata.update(doc.get("metadata", {}))

        vector = doc.get("embedding") or doc.get("vector")
        if vector is None:
            raise ValueError("Document must include 'embedding' (or 'vector').")

        return {
            "id": doc.get("id", f"{doc_type}_{uuid4().hex}"),
            "document": doc.get("document", ""),
            "embedding": vector,
            "metadata": metadata,
        }

    async def insert_prediction(self, doc: dict[str, Any]) -> None:
        payload = self._build_vector_doc(doc, "prediction")
        await self.vector_store.add_documents("predictions", [payload])
        logger.info("vector_store_operation", operation="insert", collection="predictions", doc_count=1)

    async def insert_explanation(self, doc: dict[str, Any]) -> None:
        payload = self._build_vector_doc(doc, "explanation")
        await self.vector_store.add_documents("explanations", [payload])
        logger.info("vector_store_operation", operation="insert", collection="explanations", doc_count=1)

    async def insert_alert(self, doc: dict[str, Any]) -> None:
        payload = self._build_vector_doc(doc, "alert")
        await self.vector_store.add_documents("alerts", [payload])
        logger.info("vector_store_operation", operation="insert", collection="alerts", doc_count=1)

    async def search_by_symbol(self, symbol: str, k: int = 5) -> dict[str, list[dict[str, Any]]]:
        """
        Metadata-only lookup across key collections.
        Returns the latest k docs per collection for a symbol.
        """
        collections = ["predictions", "explanations", "alerts", "risk_signals", "market_data"]
        output: dict[str, list[dict[str, Any]]] = {}

        for name in collections:
            collection = await self.vector_store.create_collection(name)
            result = collection.get(
                where={"symbol": symbol},
                limit=k,
                include=["documents", "metadatas"],
            )

            docs = result.get("documents", []) or []
            metas = result.get("metadatas", []) or []
            ids = result.get("ids", []) or []

            merged: list[dict[str, Any]] = []
            for idx, doc_text in enumerate(docs):
                merged.append(
                    {
                        "id": ids[idx] if idx < len(ids) else None,
                        "document": doc_text,
                        "metadata": metas[idx] if idx < len(metas) else {},
                    }
                )
            output[name] = merged

        logger.info("vector_store_operation", operation="search_by_symbol", symbol=symbol, k=k)
        return output


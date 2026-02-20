"""
RAG ingestion service.
Moves selected MongoDB documents into ChromaDB with embeddings.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any

import structlog
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService

logger = structlog.get_logger(__name__)


class RAGIngestionService:
    def __init__(
        self,
        db: AsyncIOMotorDatabase,
        vector_store: VectorStoreService,
        embedding_service: EmbeddingService,
    ):
        self.db = db
        self.vector_store = vector_store
        self.embedding_service = embedding_service

    @staticmethod
    def _to_iso(value: Any) -> str:
        if isinstance(value, datetime):
            return value.isoformat()
        return str(value)

    async def ingest_predictions(self, limit: int = 1000) -> int:
        """Fetch predictions from MongoDB, embed, store in ChromaDB."""
        cursor = self.db.predictions.find().sort("timestamp", -1).limit(limit)
        predictions = await cursor.to_list(length=limit)

        docs = []
        for pred in predictions:
            text = (
                f"Prediction: {pred.get('prediction', 'unknown')} "
                f"Confidence: {pred.get('confidence', 0)} "
                f"Symbol: {pred.get('symbol', 'UNKNOWN')} "
                f"Timeframe: {pred.get('timeframe', '1h')}"
            )
            embedding = await self.embedding_service.embed_text(text)
            docs.append(
                {
                    "id": str(pred.get("_id")),
                    "document": text,
                    "embedding": embedding,
                    "metadata": {
                        "symbol": pred.get("symbol", "UNKNOWN"),
                        "timeframe": pred.get("timeframe", "1h"),
                        "type": "prediction",
                        "timestamp": self._to_iso(pred.get("timestamp", "")),
                        "confidence": float(pred.get("confidence", 0.0)),
                    },
                }
            )

        await self.vector_store.add_documents("predictions", docs)
        logger.info("rag_ingestion", collection="predictions", ingested=len(docs), limit=limit)
        return len(docs)

    async def ingest_explanations(self, limit: int = 1000) -> int:
        cursor = self.db.explanations.find().sort("timestamp", -1).limit(limit)
        explanations = await cursor.to_list(length=limit)

        docs = []
        for exp in explanations:
            narrative = exp.get("narrative", "")
            pred = exp.get("prediction", "unknown")
            conf = exp.get("confidence", 0)
            text = f"Explanation for {pred} ({conf}): {narrative}"
            embedding = await self.embedding_service.embed_text(text)
            docs.append(
                {
                    "id": str(exp.get("_id")),
                    "document": text,
                    "embedding": embedding,
                    "metadata": {
                        "symbol": exp.get("symbol", "UNKNOWN"),
                        "timeframe": exp.get("timeframe", "1h"),
                        "type": "explanation",
                        "timestamp": self._to_iso(exp.get("timestamp", "")),
                        "confidence": float(exp.get("confidence", 0.0)),
                    },
                }
            )

        await self.vector_store.add_documents("explanations", docs)
        logger.info("rag_ingestion", collection="explanations", ingested=len(docs), limit=limit)
        return len(docs)

    async def ingest_alerts(self, limit: int = 1000) -> int:
        cursor = self.db.alerts.find().sort("created_at", -1).limit(limit)
        alerts = await cursor.to_list(length=limit)

        docs = []
        for alert in alerts:
            text = (
                f"Alert {alert.get('severity', 'info')}: {alert.get('message', '')} "
                f"Type: {alert.get('type', 'unknown')}"
            )
            embedding = await self.embedding_service.embed_text(text)
            docs.append(
                {
                    "id": str(alert.get("_id")),
                    "document": text,
                    "embedding": embedding,
                    "metadata": {
                        "symbol": alert.get("symbol", "UNKNOWN"),
                        "timeframe": alert.get("timeframe", "1h"),
                        "type": "alert",
                        "timestamp": self._to_iso(
                            alert.get("timestamp", alert.get("created_at", ""))
                        ),
                        "severity": alert.get("severity", "info"),
                    },
                }
            )

        await self.vector_store.add_documents("alerts", docs)
        logger.info("rag_ingestion", collection="alerts", ingested=len(docs), limit=limit)
        return len(docs)

    async def ingest_all(
        self,
        limit_per_collection: int = 1000,
        reset_collections: bool = False,
    ) -> dict[str, int]:
        """Ingest all document types into ChromaDB."""
        if reset_collections:
            await self.vector_store.reset_collection("predictions")
            await self.vector_store.reset_collection("explanations")
            await self.vector_store.reset_collection("alerts")

        predictions = await self.ingest_predictions(limit=limit_per_collection)
        explanations = await self.ingest_explanations(limit=limit_per_collection)
        alerts = await self.ingest_alerts(limit=limit_per_collection)
        summary = {
            "predictions": predictions,
            "explanations": explanations,
            "alerts": alerts,
            "total": predictions + explanations + alerts,
        }
        logger.info("rag_ingestion_completed", **summary)
        return summary

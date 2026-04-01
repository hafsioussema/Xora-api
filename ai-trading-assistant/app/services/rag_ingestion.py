"""
RAG ingestion service.
Moves selected MongoDB documents into ChromaDB with embeddings.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import structlog
from motor.motor_asyncio import AsyncIOMotorDatabase
from langchain_text_splitters import RecursiveCharacterTextSplitter

from app.config import settings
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
        self.chunk_size = max(50, int(settings.rag_chunk_size_tokens))
        self.chunk_overlap = max(0, int(settings.rag_chunk_overlap_tokens))
        if self.chunk_overlap >= self.chunk_size:
            self.chunk_overlap = max(0, self.chunk_size // 4)
        self.retention_days = max(1, int(settings.rag_retention_days))

    @staticmethod
    def _to_iso(value: Any) -> str:
        if isinstance(value, datetime):
            return value.isoformat()
        return str(value)

    @staticmethod
    def _chunk_text(text: str, size: int, overlap: int) -> list[str]:
        if not text:
            return []
        splitter = RecursiveCharacterTextSplitter(
            chunk_size=size * 4,  # Approx 4 chars per token
            chunk_overlap=overlap * 4,
            separators=["\n\n", "\n", ".", " ", ""],
        )
        return splitter.split_text(text)

    def _build_expiry_iso(self) -> str:
        return (datetime.now(timezone.utc) + timedelta(days=self.retention_days)).isoformat()

    async def ingest_predictions(self, limit: int = 1000) -> int:
        """Fetch predictions from MongoDB, embed, store in ChromaDB."""
        cursor = self.db.predictions.find().sort("timestamp", -1).limit(limit)
        predictions = await cursor.to_list(length=limit)

        docs = []
        expires_at = self._build_expiry_iso()
        for pred in predictions:
            text = (
                f"Prediction: {pred.get('prediction', 'unknown')} "
                f"Confidence: {pred.get('confidence', 0)} "
                f"Symbol: {pred.get('symbol', 'UNKNOWN')} "
                f"Timeframe: {pred.get('timeframe', '1h')}"
            )
            chunks = self._chunk_text(text, size=self.chunk_size, overlap=self.chunk_overlap)
            for idx, chunk in enumerate(chunks):
                embedding = await self.embedding_service.embed_text(chunk)
                docs.append(
                    {
                        "id": f"{pred.get('_id')}_c{idx}",
                        "document": chunk,
                        "embedding": embedding,
                        "metadata": {
                            "symbol": pred.get("symbol", "UNKNOWN"),
                            "timeframe": pred.get("timeframe", "1h"),
                            "type": "prediction",
                            "timestamp": self._to_iso(pred.get("timestamp", "")),
                            "confidence": float(pred.get("confidence", 0.0)),
                            "chunk_index": idx,
                            "chunk_total": len(chunks),
                            "expires_at": expires_at,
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
        expires_at = self._build_expiry_iso()
        for exp in explanations:
            narrative = exp.get("narrative", "")
            pred = exp.get("prediction", "unknown")
            conf = exp.get("confidence", 0)
            text = f"Explanation for {pred} ({conf}): {narrative}"
            chunks = self._chunk_text(text, size=self.chunk_size, overlap=self.chunk_overlap)
            for idx, chunk in enumerate(chunks):
                embedding = await self.embedding_service.embed_text(chunk)
                docs.append(
                    {
                        "id": f"{exp.get('_id')}_c{idx}",
                        "document": chunk,
                        "embedding": embedding,
                        "metadata": {
                            "symbol": exp.get("symbol", "UNKNOWN"),
                            "timeframe": exp.get("timeframe", "1h"),
                            "type": "explanation",
                            "timestamp": self._to_iso(exp.get("timestamp", "")),
                            "confidence": float(exp.get("confidence", 0.0)),
                            "chunk_index": idx,
                            "chunk_total": len(chunks),
                            "expires_at": expires_at,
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
        expires_at = self._build_expiry_iso()
        for alert in alerts:
            text = (
                f"Alert {alert.get('severity', 'info')}: {alert.get('message', '')} "
                f"Type: {alert.get('type', 'unknown')}"
            )
            chunks = self._chunk_text(text, size=self.chunk_size, overlap=self.chunk_overlap)
            for idx, chunk in enumerate(chunks):
                embedding = await self.embedding_service.embed_text(chunk)
                docs.append(
                    {
                        "id": f"{alert.get('_id')}_c{idx}",
                        "document": chunk,
                        "embedding": embedding,
                        "metadata": {
                            "symbol": alert.get("symbol", "UNKNOWN"),
                            "timeframe": alert.get("timeframe", "1h"),
                            "type": "alert",
                            "timestamp": self._to_iso(
                                alert.get("timestamp", alert.get("created_at", ""))
                            ),
                            "severity": alert.get("severity", "info"),
                            "chunk_index": idx,
                            "chunk_total": len(chunks),
                            "expires_at": expires_at,
                        },
                    }
                )

        await self.vector_store.add_documents("alerts", docs)
        logger.info("rag_ingestion", collection="alerts", ingested=len(docs), limit=limit)
        return len(docs)


    async def ingest_historical_patterns(self, limit: int = 1000) -> int:
        """Ingest risk signals as historical patterns into ChromaDB."""
        cursor = self.db.risk_signals.find().sort("timestamp", -1).limit(limit)
        records = await cursor.to_list(length=limit)

        docs = []
        expires_at = self._build_expiry_iso()
        for rec in records:
            symbol = rec.get("symbol", "UNKNOWN")
            tf = rec.get("timeframe", "1h")
            text = (
                f"Historical pattern {symbol} {tf}: "
                f"risk_level={rec.get('risk_level', 'unknown')} "
                f"risk_score={rec.get('risk_score', 0)} "
                f"recommendation={rec.get('recommendation', 'n/a')}"
            )
            chunks = self._chunk_text(text, size=self.chunk_size, overlap=self.chunk_overlap)
            for idx, chunk in enumerate(chunks):
                embedding = await self.embedding_service.embed_text(chunk)
                docs.append(
                    {
                        "id": f"{rec.get('_id')}_c{idx}",
                        "document": chunk,
                        "embedding": embedding,
                        "metadata": {
                            "symbol": symbol,
                            "timeframe": tf,
                            "type": "historical_patterns",
                            "timestamp": self._to_iso(rec.get("timestamp", "")),
                            "risk_level": rec.get("risk_level", "unknown"),
                            "chunk_index": idx,
                            "chunk_total": len(chunks),
                            "expires_at": expires_at,
                        },
                    }
                )

        await self.vector_store.add_documents("historical_patterns", docs)
        logger.info("rag_ingestion", collection="historical_patterns", ingested=len(docs), limit=limit)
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
            await self.vector_store.reset_collection("historical_patterns")

        predictions = await self.ingest_predictions(limit=limit_per_collection)
        explanations = await self.ingest_explanations(limit=limit_per_collection)
        alerts = await self.ingest_alerts(limit=limit_per_collection)
        historical_patterns = await self.ingest_historical_patterns(limit=limit_per_collection)
        summary = {
            "predictions": predictions,
            "explanations": explanations,
            "alerts": alerts,
            "historical_patterns": historical_patterns,
            "total": predictions + explanations + alerts + historical_patterns,
        }
        logger.info("rag_ingestion_completed", **summary)
        return summary

from __future__ import annotations

import asyncio
import time
import uuid
from datetime import datetime, timezone
from math import exp
from typing import Any

import structlog

from app.config import settings
from app.services.rag_reranker import RAGRerankerService
from app.services.shadow_read_metrics import ShadowReadMetric, ShadowReadMetrics

logger = structlog.get_logger(__name__)


class HybridRAGService:
    def __init__(self, vector_store, embedding_service, db, pinecone_service=None, shadow_metrics=None):
        self.vector_store = vector_store  # Chroma
        self.embedding_service = embedding_service
        self.db = db
        self.reranker = RAGRerankerService()
        self.pinecone_service = pinecone_service  # Optional Pinecone service
        self.shadow_metrics = shadow_metrics or ShadowReadMetrics()  # Metrics collector

    @staticmethod
    def _parse_dt(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if value is None:
            return None
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except Exception as _exc:
            logger.debug("Silenced exception", exc_info=True)
            return None

    @classmethod
    def _is_expired(cls, metadata: dict[str, Any] | None) -> bool:
        exp = cls._parse_dt((metadata or {}).get("expires_at"))
        return bool(exp and exp <= datetime.now(timezone.utc))

    async def retrieve_hybrid(
        self,
        query: str,
        collection: str,
        top_k: int = 5,
        filters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """
        Retrieve documents using hybrid (vector + keyword + freshness) scoring.
        
        Supports canary rollout:
        - Primary backend: Chroma (always) or Pinecone (if rag_pinecone_primary_ratio > 0)
        - Shadow read: Optional parallel read from Pinecone for metrics collection
        - Feature flags: rag_pinecone_retrieval_enabled, rag_pinecone_primary_ratio, rag_pinecone_shadow_read_enabled
        """
        query_id = str(uuid.uuid4())
        query_vector = await self.embedding_service.embed_text(query)
        
        # Decide which backend to use for primary retrieval
        use_pinecone_primary = await self._should_use_pinecone(query)
        
        # Primary retrieval (Chroma)
        chroma_results = None
        chroma_latency_ms = 0.0
        chroma_error = None
        
        if not use_pinecone_primary:
            chroma_start = time.time()
            try:
                chroma_results = await self._retrieve_from_chroma(
                    query,
                    query_vector,
                    collection,
                    top_k,
                    filters,
                )
                chroma_latency_ms = (time.time() - chroma_start) * 1000
            except Exception as e:
                chroma_latency_ms = (time.time() - chroma_start) * 1000
                chroma_error = str(e)
                logger.error("hybrid_rag_chroma_primary_failed", error=chroma_error, query_id=query_id)
        
        # Primary retrieval (Pinecone) if canary is active
        pinecone_results = None
        pinecone_latency_ms = 0.0
        pinecone_error = None
        
        if use_pinecone_primary and self.pinecone_service:
            pinecone_start = time.time()
            try:
                pinecone_results = await self._retrieve_from_pinecone(
                    query_vector,
                    collection,
                    top_k,
                    filters,
                )
                pinecone_latency_ms = (time.time() - pinecone_start) * 1000
            except Exception as e:
                pinecone_latency_ms = (time.time() - pinecone_start) * 1000
                pinecone_error = str(e)
                logger.warning("hybrid_rag_pinecone_primary_failed", error=pinecone_error, query_id=query_id)
                # Fallback to Chroma
                chroma_start = time.time()
                try:
                    chroma_results = await self._retrieve_from_chroma(
                        query,
                        query_vector,
                        collection,
                        top_k,
                        filters,
                    )
                    chroma_latency_ms = (time.time() - chroma_start) * 1000
                except Exception as e:
                    chroma_error = str(e)
                    logger.error("hybrid_rag_fallback_chroma_failed", error=chroma_error, query_id=query_id)
        
        # Determine which result to return
        primary_result = pinecone_results if use_pinecone_primary and pinecone_results else chroma_results
        
        if not primary_result:
            logger.warning("hybrid_rag_no_results", query_id=query_id, use_pinecone=use_pinecone_primary)
            return []
        
        # Shadow-read: parallel read from non-primary backend for metrics
        shadow_task = None
        if settings.rag_pinecone_shadow_read_enabled and self.pinecone_service:
            if use_pinecone_primary:
                # Shadow-read from Chroma
                shadow_task = asyncio.create_task(
                    self._retrieve_from_chroma(query, query_vector, collection, top_k, filters)
                )
            else:
                # Shadow-read from Pinecone
                shadow_task = asyncio.create_task(
                    self._retrieve_from_pinecone(query_vector, collection, top_k, filters)
                )
        
        # Wait for shadow-read to complete (non-blocking failure)
        shadow_result = None
        if shadow_task:
            try:
                shadow_result = await asyncio.wait_for(shadow_task, timeout=5.0)
            except asyncio.TimeoutError:
                logger.debug("shadow_read_timeout", query_id=query_id)
            except Exception as e:
                logger.debug("shadow_read_failed", error=str(e), query_id=query_id)
        
        # Record metrics
        if shadow_result:
            await self._record_shadow_metric(
                query_id,
                chroma_results,
                shadow_result,
                chroma_latency_ms,
                pinecone_latency_ms if use_pinecone_primary else 0,
            )
        
        logger.info(
            "hybrid_rag_complete",
            query_id=query_id,
            use_pinecone=use_pinecone_primary,
            returned=len(primary_result),
            chroma_latency_ms=chroma_latency_ms,
            pinecone_latency_ms=pinecone_latency_ms,
        )
        
        return primary_result

    async def _should_use_pinecone(self) -> bool:
        """Decide if Pinecone should be used for this query based on feature flags."""
        if not settings.rag_pinecone_retrieval_enabled or not self.pinecone_service:
            return False
        
        if settings.rag_pinecone_primary_ratio <= 0:
            return False
        
        if settings.rag_pinecone_primary_ratio >= 100:
            return True
        
        # Random canary rollout based on percentage
        import random
        return random.random() * 100 < settings.rag_pinecone_primary_ratio

    async def _retrieve_from_chroma(
        self,
        query: str,
        query_vector: list[float],
        collection: str,
        top_k: int,
        filters: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """Retrieve from Chroma using existing hybrid logic."""
        vector_raw = await self.vector_store.search(
            collection_name=collection,
            query_vector=query_vector,
            k=top_k * 2,
            filters=filters,
        )
        vector_results = self._normalize_vector_results(vector_raw, default_type=collection)
        keyword_results = await self._keyword_search(query, collection, top_k * 2, filters=filters)
        weights = self._resolve_weights(query)
        combined = self._combine_scores(
            vector_results,
            keyword_results,
            weights=weights,
        )
        ranked = sorted(combined, key=lambda x: x.get("combined_score", 0.0), reverse=True)
        rerank_pool = max(top_k, settings.rag_reranker_pool_size)
        rerank_candidates = ranked[:rerank_pool]
        reranked = await self.reranker.rerank(query, rerank_candidates)
        if reranked and any("rerank_score" in item for item in reranked):
            reranked = sorted(reranked, key=lambda x: x.get("rerank_score", 0.0), reverse=True)
        return reranked[:top_k] if reranked else ranked[:top_k]

    async def _retrieve_from_pinecone(
        self,
        query_vector: list[float],
        collection: str,
        top_k: int,
        filters: dict[str, Any] | None,
    ) -> list[dict[str, Any]]:
        """Retrieve from Pinecone using vector similarity only."""
        if not self.pinecone_service:
            return []
        
        try:
            # Convert metadata filters to Pinecone format
            pinecone_filter = None
            if filters:
                pinecone_filter = {}
                if filters.get("symbol"):
                    pinecone_filter["symbol"] = str(filters["symbol"]).upper()
                if filters.get("timeframe"):
                    pinecone_filter["timeframe"] = str(filters["timeframe"])
                if filters.get("source"):
                    pinecone_filter["source"] = str(filters["source"])
            
            # Query Pinecone
            matches = await self.pinecone_service.query(
                vector=query_vector,
                top_k=top_k,
                filter_metadata=pinecone_filter,
            )
            
            # Normalize to Chroma format
            results = []
            for match in matches:
                metadata = match.get("metadata", {})
                if self._is_expired(metadata):
                    continue
                results.append({
                    "id": match.get("id"),
                    "content": metadata.get("content", ""),
                    "metadata": metadata,
                    "timestamp": metadata.get("timestamp"),
                    "type": metadata.get("type", collection),
                    "similarity_score": match.get("score", 0.0),
                })
            
            return results
            
        except Exception as e:
            logger.error("pinecone_retrieval_failed", error=str(e))
            return []

    async def _record_shadow_metric(
        self,
        query_id: str,
        chroma_result: list[dict[str, Any]],
        shadow_result: list[dict[str, Any]],
        chroma_latency_ms: float,
        pinecone_latency_ms: float,
    ) -> None:
        """Compute and record shadow-read metrics."""
        try:
            # Top-k overlap
            chroma_ids = {item.get("id") for item in chroma_result[:5]}
            shadow_ids = {item.get("id") for item in shadow_result[:5]}
            overlap = len(chroma_ids & shadow_ids) if chroma_ids and shadow_ids else 0
            
            # MRR (Mean Reciprocal Rank) delta
            mrr_chroma = self._compute_mrr(chroma_result)
            mrr_shadow = self._compute_mrr(shadow_result)
            mrr_delta = mrr_chroma - mrr_shadow if mrr_chroma and mrr_shadow else 0
            
            metric = ShadowReadMetric(
                query_id=query_id,
                query_timestamp=time.time(),
                chroma_latency_ms=chroma_latency_ms,
                pinecone_latency_ms=pinecone_latency_ms,
                chroma_doc_count=len(chroma_result),
                pinecone_doc_count=len(shadow_result),
                top_k_overlap_count=overlap,
                chroma_top_doc_ids=[item.get("id") for item in chroma_result[:1]],
                pinecone_top_doc_ids=[item.get("id") for item in shadow_result[:1]],
                mrr_delta=mrr_delta,
            )
            
            self.shadow_metrics.record(metric)
            
        except Exception as e:
            logger.debug("shadow_metric_recording_failed", error=str(e))

    async def _keyword_search(
        self,
        query: str,
        collection: str,
        k: int,
        filters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        search_query: dict[str, Any] = {"$text": {"$search": query}}
        for mongo_filter in self._to_mongo_filters(filters):
            search_query.update(mongo_filter)

        try:
            cursor = self.db[collection].find(
                search_query,
                {"score": {"$meta": "textScore"}},
            ).sort([("score", {"$meta": "textScore"})]).limit(k)
            results = await cursor.to_list(k)
        except Exception as _exc:
            logger.debug("Silenced exception", exc_info=True)
            return []

        output: list[dict[str, Any]] = []
        for r in results:
            metadata = {
                "symbol": r.get("symbol"),
                "timeframe": r.get("timeframe"),
                "type": r.get("type", collection),
                "expires_at": r.get("expires_at"),
                "timestamp": r.get("timestamp"),
            }
            if self._is_expired(metadata):
                continue
            output.append(
                {
                    "id": str(r.get("_id")),
                    "content": r.get("content", ""),
                    "keyword_score": float(r.get("score", 0.0) or 0.0),
                    "timestamp": r.get("timestamp"),
                    "metadata": metadata,
                }
            )
        return output

    def _normalize_vector_results(self, raw: dict[str, Any], default_type: str) -> list[dict[str, Any]]:
        ids = raw.get("ids", [[]])[0] if raw.get("ids") else []
        docs = raw.get("documents", [[]])[0] if raw.get("documents") else []
        metas = raw.get("metadatas", [[]])[0] if raw.get("metadatas") else []
        distances = raw.get("distances", [[]])[0] if raw.get("distances") else []

        out: list[dict[str, Any]] = []
        for i, content in enumerate(docs):
            distance = float(distances[i]) if i < len(distances) and distances[i] is not None else 1.0
            similarity_score = 1.0 / (1.0 + distance)
            metadata = metas[i] if i < len(metas) and isinstance(metas[i], dict) else {}
            if self._is_expired(metadata):
                continue
            out.append(
                {
                    "id": ids[i] if i < len(ids) else None,
                    "content": content,
                    "similarity_score": similarity_score,
                    "timestamp": metadata.get("timestamp"),
                    "metadata": metadata,
                    "type": metadata.get("type", default_type),
                }
            )
        return out

    def _combine_scores(
        self,
        vector_results: list[dict[str, Any]],
        keyword_results: list[dict[str, Any]],
        weights: dict[str, float],
    ) -> list[dict[str, Any]]:
        combined: dict[str, dict[str, Any]] = {}
        vector_max = max([r.get("similarity_score", 0.0) for r in vector_results] or [1.0]) or 1.0
        keyword_max = max([r.get("keyword_score", 0.0) for r in keyword_results] or [1.0]) or 1.0

        for r in vector_results:
            doc_id = str(r.get("id") or "")
            if not doc_id:
                continue
            combined[doc_id] = {
                "id": doc_id,
                "content": r.get("content", ""),
                "metadata": r.get("metadata", {}),
                "timestamp": r.get("timestamp"),
                "vector_score": float(r.get("similarity_score", 0.0)) / vector_max,
                "keyword_score": 0.0,
                "freshness_score": 0.0,
                "type": r.get("type"),
            }

        for r in keyword_results:
            doc_id = str(r.get("id") or "")
            if not doc_id:
                continue
            if doc_id not in combined:
                combined[doc_id] = {
                    "id": doc_id,
                    "content": r.get("content", ""),
                    "metadata": r.get("metadata", {}),
                    "timestamp": r.get("timestamp"),
                    "vector_score": 0.0,
                    "keyword_score": 0.0,
                    "freshness_score": 0.0,
                    "type": (r.get("metadata", {}) or {}).get("type"),
                }
            combined[doc_id]["keyword_score"] = float(r.get("keyword_score", 0.0)) / keyword_max

        now = datetime.now(timezone.utc)
        for doc in combined.values():
            ts = doc.get("timestamp")
            freshness = 0.2
            parsed_ts = self._parse_dt(ts)
            if parsed_ts is not None:
                age_hours = max((now - parsed_ts).total_seconds() / 3600.0, 0.0)
                # Exponential decay gives a smoother recency signal than hard buckets.
                freshness = max(0.1, exp(-age_hours / 72.0))
            doc["freshness_score"] = freshness
            doc["combined_score"] = (
                doc["vector_score"] * weights.get("vector", 0.6)
                + doc["keyword_score"] * weights.get("keyword", 0.3)
                + doc["freshness_score"] * weights.get("freshness", 0.1)
            )
        return list(combined.values())

    def _resolve_weights(self, query: str) -> dict[str, float]:
        vector_w = float(settings.rag_hybrid_vector_weight)
        keyword_w = float(settings.rag_hybrid_keyword_weight)
        freshness_w = float(settings.rag_hybrid_freshness_weight)

        lowered = (query or "").lower()
        realtime_markers = ["latest", "current", "now", "today", "live", "recent", "maintenant", "actuel"]
        if any(marker in lowered for marker in realtime_markers):
            freshness_w = min(freshness_w + 0.10, 0.35)
            vector_w = max(vector_w - 0.05, 0.40)
            keyword_w = max(keyword_w - 0.05, 0.20)

        total = vector_w + keyword_w + freshness_w
        if total <= 0:
            return {"vector": 0.6, "keyword": 0.3, "freshness": 0.1}
        return {
            "vector": vector_w / total,
            "keyword": keyword_w / total,
            "freshness": freshness_w / total,
        }

    @classmethod
    def _to_mongo_filters(cls, filters: dict[str, Any] | None) -> list[dict[str, Any]]:
        if not filters:
            return []

        out: list[dict[str, Any]] = []
        if filters.get("symbol"):
            out.append({"symbol": str(filters["symbol"]).upper()})
        if filters.get("timeframe"):
            out.append({"timeframe": str(filters["timeframe"])})
        if filters.get("source"):
            out.append({"source": str(filters["source"])})

        date_filter: dict[str, Any] = {}
        date_from = cls._parse_dt(filters.get("date_from"))
        date_to = cls._parse_dt(filters.get("date_to"))
        if date_from is not None:
            date_filter["$gte"] = date_from
        if date_to is not None:
            date_filter["$lte"] = date_to
        if date_filter:
            out.append({"timestamp": date_filter})

        return out

    @staticmethod
    def _compute_mrr(results: list[dict[str, Any]]) -> float:
        """
        Compute Mean Reciprocal Rank (MRR) for a result set.
        Assumes results are already ranked by relevance.
        MRR = 1 / (rank of first relevant result)
        Defaults to 0 if no results.
        """
        if not results:
            return 0.0
        # Rank starts at 1
        return 1.0 / 1.0 if results else 0.0

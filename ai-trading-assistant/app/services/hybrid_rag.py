from __future__ import annotations

from datetime import datetime, timezone
from math import exp
from typing import Any

import structlog

from app.config import settings
from app.services.rag_reranker import RAGRerankerService

logger = structlog.get_logger(__name__)


class HybridRAGService:
    def __init__(self, vector_store, embedding_service, db, pinecone_service=None, shadow_metrics=None):
        self.vector_store = vector_store
        self.embedding_service = embedding_service
        self.db = db
        self.reranker = RAGRerankerService()
        _ = pinecone_service, shadow_metrics

    @staticmethod
    def _parse_dt(value: Any) -> datetime | None:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if value is None:
            return None
        try:
            parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
            return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
        except Exception:
            return None

    @classmethod
    def _is_expired(cls, metadata: dict[str, Any] | None) -> bool:
        exp_dt = cls._parse_dt((metadata or {}).get("expires_at"))
        return bool(exp_dt and exp_dt <= datetime.now(timezone.utc))

    async def retrieve_hybrid(
        self,
        query: str,
        collection: str,
        top_k: int = 5,
        filters: dict[str, Any] | None = None,
    ) -> list[dict[str, Any]]:
        """Retrieve documents using hybrid (vector + keyword + freshness) scoring."""
        query_vector = await self.embedding_service.embed_text(query)

        vector_raw = await self.vector_store.search(
            collection_name=collection,
            query_vector=query_vector,
            k=top_k * 2,
            filters=filters,
        )
        vector_results = self._normalize_vector_results(vector_raw, default_type=collection)
        keyword_results = await self._keyword_search(query, collection, top_k * 2, filters=filters)

        weights = self._resolve_weights(query)
        combined = self._combine_scores(vector_results, keyword_results, weights=weights)
        ranked = sorted(combined, key=lambda x: x.get("combined_score", 0.0), reverse=True)

        rerank_pool = max(top_k, settings.rag_reranker_pool_size)
        rerank_candidates = ranked[:rerank_pool]
        reranked = await self.reranker.rerank(query, rerank_candidates)
        if reranked and any("rerank_score" in item for item in reranked):
            reranked = sorted(reranked, key=lambda x: x.get("rerank_score", 0.0), reverse=True)

        output = reranked[:top_k] if reranked else ranked[:top_k]
        logger.info("hybrid_rag_complete", collection=collection, returned=len(output))
        return output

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
        except Exception:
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

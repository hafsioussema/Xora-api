from __future__ import annotations

import asyncio
import structlog
from importlib import import_module
from typing import Any

from app.config import settings

logger = structlog.get_logger(__name__)


class RAGRerankerService:
    """Optional cross-encoder reranker with graceful fallback when unavailable."""

    def __init__(self):
        self.enabled = bool(settings.rag_reranker_enabled)
        self.model_name = settings.rag_reranker_model_name
        self._model = None
        self._load_failed = False

    def _ensure_model(self) -> bool:
        if not self.enabled:
            return False
        if self._model is not None:
            return True
        if self._load_failed:
            return False
        try:
            CrossEncoder = getattr(import_module("sentence_transformers"), "CrossEncoder")
            self._model = CrossEncoder(self.model_name)
            return True
        except (Exception, ValueError, TypeError, KeyError) as exc:
            self._load_failed = True
            logger.warning(
                "rag_reranker_init_failed model=%s error=%s",
                self.model_name,
                str(exc),
            )
            return False

    async def rerank(self, query: str, candidates: list[dict[str, Any]]) -> list[dict[str, Any]]:
        if not candidates:
            return candidates
        if not self._ensure_model():
            return candidates

        pairs = [[query, str(c.get("content", ""))] for c in candidates]
        try:
            scores = await asyncio.to_thread(self._model.predict, pairs)
            for i, candidate in enumerate(candidates):
                score = float(scores[i]) if i < len(scores) else 0.0
                candidate["rerank_score"] = score
            return sorted(candidates, key=lambda x: x.get("rerank_score", 0.0), reverse=True)
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("rag_rerank_failed error=%s", str(exc))
            return candidates

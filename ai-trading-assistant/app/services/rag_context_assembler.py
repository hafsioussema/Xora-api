"""
RAG context assembly service.
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any


class ContextAssembler:
    async def assemble_context(
        self,
        retrieved_docs: list[dict[str, Any]],
        max_tokens: int = 2000,
    ) -> dict[str, Any]:
        """
        Assemble context from retrieved documents using:
        1) relevance + recency ranking
        2) deduplication
        3) token budget control
        """
        ranked = sorted(
            retrieved_docs,
            key=lambda x: (
                float(x.get("similarity_score", 0.0)) * 0.7
                + self._time_weight(x.get("timestamp")) * 0.3
            ),
            reverse=True,
        )

        seen_ids: set[str] = set()
        deduped: list[dict[str, Any]] = []
        for doc in ranked:
            doc_id = str(doc.get("id"))
            if doc_id not in seen_ids:
                deduped.append(doc)
                seen_ids.add(doc_id)

        context_parts: list[str] = []
        token_count = 0
        used_count = 0

        for doc in deduped:
            doc_text = self._format_document(doc)
            doc_tokens = len(doc_text.split())
            if token_count + doc_tokens > max_tokens:
                break
            context_parts.append(doc_text)
            token_count += doc_tokens
            used_count += 1

        context = "\n\n".join(context_parts)
        return {
            "context": context,
            "token_count": token_count,
            "document_count": used_count,
        }

    def _time_weight(self, timestamp: str | None) -> float:
        """Recent documents get higher weight."""
        if not timestamp:
            return 0.2

        try:
            ts = timestamp.replace("Z", "+00:00")
            doc_time = datetime.fromisoformat(ts)
            if doc_time.tzinfo is None:
                doc_time = doc_time.replace(tzinfo=timezone.utc)
            now = datetime.now(timezone.utc)
            age_hours = (now - doc_time.astimezone(timezone.utc)).total_seconds() / 3600.0
        except Exception as _exc:
            pass  # nosec - intentionally swallowed
            return 0.2

        if age_hours < 1:
            return 1.0
        if age_hours < 24:
            return 0.8
        if age_hours < 7 * 24:
            return 0.5
        return 0.2

    def _format_document(self, doc: dict[str, Any]) -> str:
        metadata = doc.get("metadata", {}) or {}
        return (
            "[Document]\n"
            f"Type: {doc.get('type')}\n"
            f"Symbol: {metadata.get('symbol')}\n"
            f"Timestamp: {metadata.get('timestamp')}\n"
            f"Content: {doc.get('content')}\n"
        )


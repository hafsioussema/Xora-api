import structlog
import json
from datetime import datetime, timezone
from typing import Dict, Any, Tuple

from app.services.intent_classifier import UserIntent
from app.models.user_memory import UserPreferences, SessionSummary
from app.utils.performance_monitor import PerformanceMonitor


logger = structlog.get_logger(__name__)


class ChatAgentContextMixin:
    """Handles the construction of context strings using history, RAG, and live data."""

    async def _build_context_with_memory(
        self,
        message: str,
        history: list,
        intent: UserIntent,
        intent_params: Dict[str, Any],
        user_profile: UserPreferences,
        cross_session: SessionSummary | None,
        response_policy: Dict[str, Any],
    ) -> Tuple[str, list[str], list[dict[str, Any]]]:
        memory_lines: list[str] = []
        memory_lines.append(
            f"[User Preferences] risk={user_profile.risk_tolerance}, "
            f"timeframe={user_profile.preferred_timeframe}, "
            f"max_position_pct={user_profile.position_size_max_pct}, "
            f"reasoning={user_profile.reasoning_depth}"
        )
        if user_profile.favorite_symbols:
            memory_lines.append(f"[Favorite Symbols] {', '.join(user_profile.favorite_symbols[:5])}")
        if cross_session is not None:
            memory_lines.append(f"[Cross Session Summary] {cross_session.summary}")
            if cross_session.key_topics:
                memory_lines.append(f"[Cross Session Topics] {', '.join(cross_session.key_topics[:8])}")

        memory_lines.append(f"[Intent] {intent.value}")
        if intent_params:
            memory_lines.append(f"[Intent Params] {json.dumps(intent_params)}")
        memory_lines.append(f"[Response Policy] {json.dumps(response_policy)}")

        base, source_types, source_details = await self._build_context(message, history)
        safe_message = self._sanitize_user_context_text(message)

        history_lines: list[str] = []
        recent = history[-2:] if len(history) > 2 else history
        for m in recent:
            role = m.get("role", "user")
            content = self._sanitize_user_context_text(m.get("content", ""))
            history_lines.append(f'{role}: "{content}"')

        context = (
            "SYSTEM_CONTEXT:\n"
            f"{base}\n\n"
            "MEMORY_CONTEXT:\n"
            f"{chr(10).join(memory_lines)}\n\n"
            "CHAT_HISTORY:\n"
            f"{chr(10).join(history_lines) if history_lines else '(empty)'}\n\n"
            "USER_MESSAGE:\n"
            "---\n"
            f"{safe_message}\n"
            "---"
        )
        logger.info(
            "memory_context_stats",
            extra={
                "memory_lines": len(memory_lines),
                "history_lines": len(history_lines),
                "base_context_chars": len(base or ""),
                "full_context_chars": len(context),
            },
        )
        return context, source_types, source_details

    async def _build_context(self, message: str, history: list) -> Tuple[str, list[str], list[dict[str, Any]]]:
        """Build context + trusted source metadata from system data only."""
        lines = []
        source_types: list[str] = []
        source_details: list[dict[str, Any]] = []
        now = datetime.now(timezone.utc).isoformat()
        symbol = self._extract_symbol(message)
        timeframe = self._extract_timeframe(message)

        # Hybrid retrieval: vector + keyword + freshness.
        rag_timer = PerformanceMonitor.start_timer()
        rag_docs: list[dict[str, Any]] = []
        rag_error: str | None = None
        rag_context_chars = 0
        if self.hybrid_rag_service is not None:
            try:
                rag_docs = await self.hybrid_rag_service.retrieve_hybrid(
                    query=message,
                    collection="predictions",
                    top_k=3,
                    filters={"symbol": symbol, "timeframe": timeframe},
                )
                if not rag_docs:
                    rag_docs = await self.hybrid_rag_service.retrieve_hybrid(
                        query=message,
                        collection="historical_patterns",
                        top_k=3,
                        filters={"symbol": symbol, "timeframe": timeframe},
                    )

                if rag_docs:
                    # Adapt hybrid docs to context assembler expected shape.
                    adapted_docs: list[dict[str, Any]] = []
                    for d in rag_docs:
                        meta = d.get("metadata", {}) if isinstance(d.get("metadata", {}), dict) else {}
                        adapted_docs.append(
                            {
                                "id": d.get("id"),
                                "content": d.get("content", ""),
                                "metadata": meta,
                                "type": d.get("type", meta.get("type", "historical_patterns")),
                                "timestamp": d.get("timestamp") or meta.get("timestamp"),
                                "similarity_score": d.get("combined_score", d.get("similarity_score", 0)),
                            }
                        )
                    assembled = await self.context_assembler.assemble_context(adapted_docs, max_tokens=200)
                    lines.append("[Historical Patterns]")
                    if assembled.get("context"):
                        rag_context_chars = len(assembled["context"])
                        lines.append(assembled["context"])
                        source_types.append("rag_history")
                        source_details.append(
                            {
                                "type": "historical_pattern",
                                "content": "Hybrid retrieved context",
                                "timestamp": now,
                            }
                        )
            except (Exception, ValueError, TypeError, KeyError) as exc:
                rag_error = type(exc).__name__
                logger.warning("RAG retrieval failed: %s", exc)
        PerformanceMonitor.log_phase(
            "rag_retrieval",
            rag_timer,
            result=rag_docs,
            symbol=symbol,
            timeframe=timeframe,
            rag_context_chars=rag_context_chars,
            error=rag_error,
            skipped=(self.hybrid_rag_service is None),
        )

        # Inject market context (compressed single-line format)
        try:
            data_parts: list[str] = []
            market = await self.market_repo.get_latest(symbol, timeframe)
            if market:
                price = market.get("close", 0)
                data_parts.append(f"{symbol} ${price}")
                source_types.append("market_data")
                source_details.append(
                    {
                        "type": "market_data",
                        "content": f"{symbol} {timeframe} close={price}",
                        "timestamp": now,
                        "provider": market.get("source", "unknown"),
                    }
                )

            pred = await self.prediction_orch.ml_engine.get_latest_prediction(symbol, timeframe)
            if pred and pred.get("prediction"):
                conf = pred.get("confidence", 0)
                data_parts.append(f"pred:{pred['prediction']}({conf:.0%})")
                source_types.append("ml_prediction")
                source_details.append(
                    {
                        "type": "ml_prediction",
                        "content": f"{pred.get('prediction')} ({conf:.2f})",
                        "timestamp": now,
                        "model": pred.get("model_type", "unknown"),
                    }
                )

            risk = await self.risk_repo.get_latest(symbol, timeframe)
            if risk and risk.get("risk_level"):
                data_parts.append(f"risk:{risk.get('risk_level')}({risk.get('risk_score', 0)})")
                source_types.append("risk_engine")
                source_details.append(
                    {
                        "type": "risk_signal",
                        "content": f"{risk.get('risk_level')} ({risk.get('risk_score', 0)})",
                        "timestamp": now,
                    }
                )

            if data_parts:
                lines.append(f"[Data] {' | '.join(data_parts)}")

        except Exception:
            pass  # Non-critical — continue without context

        return "\n".join(lines), list(dict.fromkeys(source_types)), source_details

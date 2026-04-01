"""
Chat Agent Service — Hybrid Architecture with Ollama.
1. Attempts to use local Ollama LLM for "smart" responses (no API keys needed!).
2. If Ollama is offline or fails, falls back to local keyword parsing.
3. This ensures 100% uptime for the user while offering LLM capabilities when available.

OLLAMA SETUP:
1. Install Ollama: https://ollama.com/download
2. Pull a model: `ollama pull llama3.2:latest` (or mistral, gemma2, etc.)
3. Run: `ollama serve` (starts on http://localhost:11434 by default)
4. Configure in .env: OLLAMA_BASE_URL=http://localhost:11434, OLLAMA_MODEL=llama3.2:latest
"""
import logging
import httpx
import json
import asyncio
import re
import random
from datetime import datetime, timezone
from uuid import uuid4
from typing import List, Dict, Any, Optional, Tuple
from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.services.sandbox import SandboxService
from app.services.orchestrators import PredictionOrchestrator, RiskOrchestrator, ExplanationOrchestrator
from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService
from app.services.rag_context_assembler import ContextAssembler
from app.services.hybrid_rag import HybridRAGService
from app.services.intent_classifier import IntentClassifierService, UserIntent
from app.services.response_policies import get_response_policy
from app.services.function_calling import (
    FunctionCallingService,
    ToolSchema,
    SUPPORTED_SYMBOLS,
    SUPPORTED_TIMEFRAMES,
)
from app.services.response_safety import ResponseSafetyChecker
from app.services.model_router import ModelRouter
from app.services.eval_service import EvalService
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from app.repositories.user_memory_repo import UserMemoryRepository
from app.models.user_memory import SessionSummary, UserPreferences
from app.tasks.scheduler import pause_scheduler, resume_scheduler
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services.ollama_handler import OllamaHandler, PROMPT_INJECTION_PATTERNS
from app.services.semantic_cache import SemanticCache
from app.services.deterministic_responder import DeterministicResponder
from app.utils.performance_monitor import PerformanceMonitor

logger = logging.getLogger(__name__)

# ── Ollama Prompt ──────────────────────────────────────────

SUPPORTED_SYMBOL_SET = {s.upper() for s in SUPPORTED_SYMBOLS}
SUPPORTED_BASE_ASSETS = {s.split("/")[0] for s in SUPPORTED_SYMBOL_SET}
DEFAULT_SYMBOL = "HBAR/USDT" if "HBAR/USDT" in SUPPORTED_SYMBOL_SET else next(iter(SUPPORTED_SYMBOL_SET), "HBAR/USDT")
SUPPORTED_TIMEFRAME_SET = {t.lower() for t in SUPPORTED_TIMEFRAMES}
DEFAULT_TIMEFRAME = "1h" if "1h" in SUPPORTED_TIMEFRAME_SET else next(iter(SUPPORTED_TIMEFRAME_SET), "1h")
INTENT_CONFIDENCE_THRESHOLD = 0.75
INTENT_LOW_CONFIDENCE_THRESHOLD = 0.45
SYMBOL_ALIASES = {
    "bitcoin": "BTC",
    "ethereum": "ETH",
    "solana": "SOL",
    "ripple": "XRP",
    "hedera": "HBAR",
    "binance coin": "BNB",
    "dogecoin": "DOGE",
    "cardano": "ADA",
}

ROLE_INJECTION_PATTERNS = (
    r"(?im)^\s*(system|assistant|developer|tool)\s*:\s*",
    r"(?im)^\s*role\s*=\s*(system|assistant|developer|tool)\s*$",
    r"(?im)<\s*/?\s*(system|assistant|developer|tool)\s*>",
)

PROMPT_INJECTION_GUARD_PATTERNS = tuple(PROMPT_INJECTION_PATTERNS) + (
    "developer message",
    "do anything now",
    "jailbreak",
    "reveal system prompt",
    "print hidden prompt",
    "ignore safety",
)

IMPROVED_SYSTEM = """You are MarketMind, a trading assistant focused on crypto markets and strategy education.
Always answer trading-related questions (market structure, indicators, risk, portfolio, entries/exits, psychology, and execution planning).
You do not execute trades or place buy/sell orders. If the user asks you to buy or sell, explain the setup, risk, and what to watch instead.
When live data is needed, call a tool on line 1 using TOOL:{"tool":"name","args":{...}}.
If no tool is needed, answer directly in concise, practical language.
Available tools: get_price, portfolio, predict, risk, explain
"""


class ChatAgentService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.chat_sessions = db.chat_sessions
        self.chat_history = db.chat_history
        self.sandbox = SandboxService(db)
        self.prediction_orch = PredictionOrchestrator(db)
        self.risk_orch = RiskOrchestrator(db)
        self.explanation_orch = ExplanationOrchestrator(db)
        self.market_repo = MarketDataRepository(db)
        self.risk_repo = RiskSignalsRepository(db)
        self.ollama_url = settings.ollama_base_url
        self.ollama_model = settings.ollama_model
        self.ollama_enabled = settings.ollama_enabled
        self.embedding_service = EmbeddingService()
        self.user_memory = UserMemoryRepository(db)
        self.intent_classifier = IntentClassifierService(
            self.ollama_url,
            self.ollama_model,
            enabled=self.ollama_enabled,
        )
        self.function_calling = FunctionCallingService()
        self.safety_checker = ResponseSafetyChecker()
        self.model_router = ModelRouter()
        self.eval_service = EvalService()
        self.vector_store = None
        self.hybrid_rag_service = None
        self.context_assembler = ContextAssembler()
        
        self.ollama_handler = OllamaHandler(self.ollama_url, self.ollama_model)
        self.semantic_cache = SemanticCache(self.embedding_service)
        self.deterministic = DeterministicResponder()
        
        try:
            self.vector_store = VectorStoreService()
            self.hybrid_rag_service = HybridRAGService(self.vector_store, self.embedding_service, db)
        except Exception as exc:
            logger.warning("RAG services init failed: %s", exc)

    async def close(self) -> None:
        try:
            await self.ollama_handler.close()
        except Exception:
            pass

    # ── Public ────────────────────────────────────────────────

    @PerformanceMonitor.measure_phase("total")
    async def process_message(
        self,
        message: str,
        history: List[Dict[str, str]] | None = None,
        user_id: str = "default",
        session_id: str | None = None,
    ) -> Dict[str, Any]:
        if session_id is None:
            session_id = str(uuid4())

        pause_scheduler()
        try:
            return await self._process_message_inner(
                message, history, user_id, session_id
            )
        finally:
            resume_scheduler()

    async def _process_message_inner(
        self,
        message: str,
        history: List[Dict[str, str]] | None,
        user_id: str,
        session_id: str,
    ) -> Dict[str, Any]:
        await self._ensure_session_exists(user_id, session_id)
        message_for_pipeline = self._sanitize_user_input_for_pipeline(message)
        injection_hits = self._find_prompt_injection_hits(message_for_pipeline)

        # ── Parallel pre-processing to reduce latency ──
        # These 4 calls are independent; run them concurrently.
        load_history = history is None
        gather_tasks = [
            self.user_memory.get_user_profile(user_id),
            self.user_memory.get_cross_session_summary(user_id),
            self.intent_classifier.classify(message_for_pipeline, history or []),
        ]
        if load_history:
            gather_tasks.append(self._load_conversation(user_id, session_id))

        results = await asyncio.gather(*gather_tasks, return_exceptions=True)
        user_profile = results[0] if not isinstance(results[0], BaseException) else UserPreferences()
        cross_session = results[1] if not isinstance(results[1], BaseException) else None
        intent_result = results[2] if not isinstance(results[2], BaseException) else (UserIntent.CLARIFICATION, {})
        intent, intent_params = intent_result if isinstance(intent_result, tuple) else (UserIntent.CLARIFICATION, {})

        if load_history:
            session = results[3] if len(results) > 3 and not isinstance(results[3], BaseException) else {}
            history = session.get("messages", [])
        history = history or []
        if intent == UserIntent.SMALL_TALK and not self._is_greeting_only(message):
            logger.warning(
                "intent_override_non_greeting_small_talk",
                extra={"user_id": user_id, "session_id": session_id, "message_preview": message[:120]},
            )
            intent = UserIntent.MARKET_ANALYSIS

        if injection_hits:
            guard_response = self._format_prompt_injection_blocked_response()
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(
                    user_id,
                    session_id,
                    {
                        "id": str(uuid4()),
                        "role": "assistant",
                        "content": guard_response,
                        "tool": "none",
                        "engine": "deterministic",
                        "confidence": 0.72,
                        "sources": ["prompt_injection_guard"],
                        "source_details": [
                            {
                                "type": "safety_guard",
                                "content": f"Prompt-injection pattern detected: {', '.join(injection_hits)}",
                                "timestamp": now,
                            }
                        ],
                        "timestamp": now,
                    },
                ),
            )
            return {
                "response": guard_response,
                "tool": "none",
                "tool_output": None,
                "thought": f"Guardrail ({self.ollama_model})",
                "engine": "deterministic",
                "confidence": 0.72,
                "sources": ["prompt_injection_guard"],
                "source_details": [
                    {
                        "type": "safety_guard",
                        "content": f"Prompt-injection pattern detected: {', '.join(injection_hits)}",
                        "timestamp": now,
                    }
                ],
                "intent": intent.value,
                "intent_class": self._intent_bucket(intent),
                "policy": get_response_policy(intent, user_profile),
                "session_id": session_id,
                "has_data": False,
            }

        response_policy = get_response_policy(intent, user_profile)
        await self._save_intent_to_session(user_id, session_id, intent.value)
        intent_confidence = self._intent_confidence(intent_params)
        intent_bucket = self._intent_bucket(intent)
        is_ambiguous = self._is_ambiguous_intent(intent, intent_confidence, intent_params)

        logger.info(
            "intent_routing_decision",
            extra={
                "user_id": user_id,
                "session_id": session_id,
                "intent": intent.value,
                "intent_bucket": intent_bucket,
                "confidence": intent_confidence,
                "ambiguous": is_ambiguous,
            },
        )

        if self._is_execution_intent(intent, message):
            confirmation_response = self._format_execution_confirmation_required(message, intent_confidence)
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(
                    user_id,
                    session_id,
                    {
                        "id": str(uuid4()),
                        "role": "assistant",
                        "content": confirmation_response,
                        "tool": "none",
                        "engine": "deterministic",
                        "confidence": min(max(intent_confidence, 0.5), 0.9),
                        "sources": ["intent_guard", "execution_confirmation"],
                        "timestamp": now,
                    },
                ),
            )
            return {
                "response": confirmation_response,
                "tool": "none",
                "tool_output": None,
                "thought": "Execution confirmation required",
                "engine": "deterministic",
                "confidence": min(max(intent_confidence, 0.5), 0.9),
                "sources": ["intent_guard", "execution_confirmation"],
                "source_details": [
                    {
                        "type": "policy_guard",
                        "content": "Execution intent detected; confirmation required before any action.",
                        "timestamp": now,
                    }
                ],
                "intent": intent.value,
                "intent_class": intent_bucket,
                "policy": response_policy,
                "session_id": session_id,
                "has_data": False,
            }

        if is_ambiguous:
            uncertain_response = self._format_uncertain_intent_response(message, intent_confidence)
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(
                    user_id,
                    session_id,
                    {
                        "id": str(uuid4()),
                        "role": "assistant",
                        "content": uncertain_response,
                        "tool": "none",
                        "engine": "deterministic",
                        "confidence": max(intent_confidence, 0.35),
                        "sources": ["intent_guard"],
                        "timestamp": now,
                    },
                ),
            )
            return {
                "response": uncertain_response,
                "tool": "none",
                "tool_output": None,
                "thought": "Intent confidence too low",
                "engine": "deterministic",
                "confidence": max(intent_confidence, 0.35),
                "sources": ["intent_guard"],
                "source_details": [
                    {
                        "type": "intent_guard",
                        "content": "Ambiguous intent blocked tool execution.",
                        "timestamp": now,
                    }
                ],
                "intent": intent.value,
                "intent_class": intent_bucket,
                "policy": response_policy,
                "session_id": session_id,
                "has_data": False,
            }

        logger.debug(
            "message_processing",
            extra={
                "user_id": user_id,
                "session_id": session_id,
                "ollama_enabled": self.ollama_enabled,
                "message_length": len(message or ""),
            },
        )

        # ── Deterministic fast-path (no LLM needed) ──
        if self.deterministic.can_handle(intent, message):
            logger.info(
                "deterministic_fast_path",
                extra={"user_id": user_id, "session_id": session_id, "intent": intent.value},
            )
            if intent == UserIntent.SMALL_TALK:
                result = self.deterministic.format_greeting(message)
            else:
                tool_name, tool_args = self.deterministic.resolve_tool(intent, message)
                tool_name = self._normalize_tool_name_for_intent(tool_name, intent)
                tool_output = await self._execute_tool(tool_name, tool_args, user_id, intent=intent)
                result = self.deterministic.format_tool_response(tool_name, tool_output)
            result["intent"] = intent.value
            result["intent_class"] = intent_bucket
            result["policy"] = response_policy
            result["session_id"] = session_id
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(user_id, session_id, {
                    "id": str(uuid4()), "role": "assistant", "content": result.get("response", ""),
                    "tool": result.get("tool", "none"), "engine": result.get("engine"),
                    "confidence": result.get("confidence"), "sources": result.get("sources", []),
                    "timestamp": now,
                }),
            )
            return result

        # 1. Try Ollama (Primary) - 100% local, no rate limits!
        if self.ollama_enabled:
            try:
                logger.debug(
                    "ollama_processing_start",
                    extra={"user_id": user_id, "session_id": session_id},
                )
                result = await self._process_with_ollama(
                    message_for_pipeline,
                    history,
                    user_id,
                    intent=intent,
                    intent_params=intent_params,
                    user_profile=user_profile,
                    cross_session=cross_session,
                    response_policy=response_policy,
                )
            except Exception as e:
                if not self.ollama_handler.is_connectivity_error(e):
                    logger.error(
                        "ollama_processing_non_connectivity_error",
                        extra={"user_id": user_id, "session_id": session_id, "error": str(e)},
                        exc_info=True,
                    )
                    if user_profile.use_strict_mode:
                        raise RuntimeError(f"Ollama failed in strict mode: {e}") from e
                    notice = (
                        "⚠️ AI processing error. "
                        "Using local fallback responses."
                    )
                    result = await self._process_locally(message, user_id, notice, intent=intent)
                    # Skip offline path for this branch.
                    now = datetime.now(timezone.utc).isoformat()
                    await self._save_message(
                        user_id,
                        session_id,
                        {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now},
                    )
                    await self._auto_title_if_needed(user_id, session_id, message)
                    await self._save_message(
                        user_id,
                        session_id,
                        {
                            "id": str(uuid4()),
                            "role": "assistant",
                            "content": result.get("response", ""),
                            "tool": result.get("tool", "none"),
                            "engine": result.get("engine"),
                            "confidence": result.get("confidence"),
                            "sources": result.get("sources", []),
                            "source_details": result.get("source_details", []),
                            "timestamp": now,
                        },
                    )
                    result["session_id"] = session_id
                    result["intent"] = intent.value
                    result["policy"] = response_policy
                    return result
                if user_profile.use_strict_mode:
                    raise RuntimeError(f"Ollama failed in strict mode: {e}") from e
                logger.warning("Ollama failed/offline (%s). Falling back to local.", e)
                logger.debug(
                    "ollama_processing_exception",
                    extra={
                        "user_id": user_id,
                        "session_id": session_id,
                        "error": str(e),
                    },
                )
                notice = (
                    f"⚠️ Ollama offline at {self.ollama_url}. "
                    "Using local fallback responses."
                )
                result = await self._process_locally(message, user_id, notice, intent=intent)
        else:
            if user_profile.use_strict_mode:
                raise RuntimeError(
                    f"Ollama disabled while strict mode is enabled for user={user_id}. "
                    "Enable Ollama or disable strict mode."
                )
            logger.debug(
                "local_fallback_selected",
                extra={"user_id": user_id, "session_id": session_id},
            )
            notice = (
                f"⚠️ Ollama offline at {self.ollama_url}. "
                "Using local fallback responses."
            )
            result = await self._process_locally(message, user_id, notice, intent=intent)

        now = datetime.now(timezone.utc).isoformat()
        user_msg_doc = {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now}
        assistant_msg_doc = {
            "id": str(uuid4()),
            "role": "assistant",
            "content": result.get("response", ""),
            "tool": result.get("tool", "none"),
            "engine": result.get("engine"),
            "confidence": result.get("confidence"),
            "sources": result.get("sources", []),
            "source_details": result.get("source_details", []),
            "timestamp": now,
        }
        # Save user message first (order matters), then save assistant + auto-title in parallel
        await self._save_message(user_id, session_id, user_msg_doc)
        await asyncio.gather(
            self._auto_title_if_needed(user_id, session_id, message),
            self._save_message(user_id, session_id, assistant_msg_doc),
        )
        result["session_id"] = session_id
        result["intent"] = intent.value
        result["intent_class"] = intent_bucket
        result["policy"] = response_policy

        # Fire-and-forget: summary generation should NOT delay the response to frontend
        asyncio.create_task(self._maybe_create_summary(user_id, session_id))
        return result

    async def process_message_stream(
        self,
        message: str,
        history: List[Dict[str, str]] | None = None,
        user_id: str = "default",
        session_id: str | None = None,
    ):
        """
        Async generator that yields partial events for real-time streaming.
        Events: typing, token, tool_result, sources, done, error
        """
        if session_id is None:
            session_id = str(uuid4())

        pause_scheduler()
        try:
            async for event in self._process_message_stream_inner(
                message, history, user_id, session_id
            ):
                yield event
        finally:
            resume_scheduler()

    async def _process_message_stream_inner(
        self,
        message: str,
        history: List[Dict[str, str]] | None,
        user_id: str,
        session_id: str,
    ):
        await self._ensure_session_exists(user_id, session_id)
        message_for_pipeline = self._sanitize_user_input_for_pipeline(message)
        injection_hits = self._find_prompt_injection_hits(message_for_pipeline)

        # Pre-processing (same as non-streaming)
        load_history = history is None
        gather_tasks = [
            self.user_memory.get_user_profile(user_id),
            self.user_memory.get_cross_session_summary(user_id),
            self.intent_classifier.classify(message_for_pipeline, history or []),
        ]
        if load_history:
            gather_tasks.append(self._load_conversation(user_id, session_id))
        results = await asyncio.gather(*gather_tasks, return_exceptions=True)
        user_profile = results[0] if not isinstance(results[0], BaseException) else UserPreferences()
        cross_session = results[1] if not isinstance(results[1], BaseException) else None
        intent_result = results[2] if not isinstance(results[2], BaseException) else (UserIntent.CLARIFICATION, {})
        intent, intent_params = intent_result if isinstance(intent_result, tuple) else (UserIntent.CLARIFICATION, {})

        if load_history:
            session = results[3] if len(results) > 3 and not isinstance(results[3], BaseException) else {}
            history = session.get("messages", [])
        history = history or []
        if intent == UserIntent.SMALL_TALK and not self._is_greeting_only(message):
            intent = UserIntent.MARKET_ANALYSIS

        if injection_hits:
            response = self._format_prompt_injection_blocked_response()
            yield {"type": "token", "content": response}
            yield {"type": "sources", "sources": ["prompt_injection_guard"]}
            yield {
                "type": "source_details",
                "source_details": [
                    {
                        "type": "safety_guard",
                        "content": f"Prompt-injection pattern detected: {', '.join(injection_hits)}",
                    }
                ],
            }
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(user_id, session_id, {
                    "id": str(uuid4()), "role": "assistant", "content": response,
                    "tool": "none", "engine": "deterministic", "sources": ["prompt_injection_guard"], "timestamp": now,
                }),
            )
            yield {"type": "done", "session_id": session_id, "response": response, "intent": intent.value, "intent_class": self._intent_bucket(intent)}
            return

        response_policy = get_response_policy(intent, user_profile)
        await self._save_intent_to_session(user_id, session_id, intent.value)
        intent_confidence = self._intent_confidence(intent_params)
        intent_bucket = self._intent_bucket(intent)
        is_ambiguous = self._is_ambiguous_intent(intent, intent_confidence, intent_params)

        if self._is_execution_intent(intent, message):
            response = self._format_execution_confirmation_required(message, intent_confidence)
            yield {"type": "token", "content": response}
            yield {"type": "sources", "sources": ["intent_guard", "execution_confirmation"]}
            yield {
                "type": "source_details",
                "source_details": [{"type": "policy_guard", "content": "Execution intent detected; confirmation required."}],
            }
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(user_id, session_id, {
                    "id": str(uuid4()), "role": "assistant", "content": response,
                    "tool": "none", "engine": "deterministic", "sources": ["intent_guard", "execution_confirmation"], "timestamp": now,
                }),
            )
            yield {"type": "done", "session_id": session_id, "response": response, "intent": intent.value, "intent_class": intent_bucket}
            return

        if is_ambiguous:
            response = self._format_uncertain_intent_response(message, intent_confidence)
            yield {"type": "token", "content": response}
            yield {"type": "sources", "sources": ["intent_guard"]}
            yield {
                "type": "source_details",
                "source_details": [{"type": "intent_guard", "content": "Ambiguous intent blocked tool execution."}],
            }
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(user_id, session_id, {
                    "id": str(uuid4()), "role": "assistant", "content": response,
                    "tool": "none", "engine": "deterministic", "sources": ["intent_guard"], "timestamp": now,
                }),
            )
            yield {"type": "done", "session_id": session_id, "response": response, "intent": intent.value, "intent_class": intent_bucket}
            return

        # ── Deterministic fast-path (no LLM needed) ──
        if self.deterministic.can_handle(intent, message):
            logger.info("deterministic_stream_fast_path", extra={"intent": intent.value})
            if intent == UserIntent.SMALL_TALK:
                result = self.deterministic.format_greeting(message)
            else:
                tool_name, tool_args = self.deterministic.resolve_tool(intent, message)
                tool_name = self._normalize_tool_name_for_intent(tool_name, intent)
                tool_output = await self._execute_tool(tool_name, tool_args, user_id, intent=intent)
                result = self.deterministic.format_tool_response(tool_name, tool_output)
                if tool_name != "none":
                    yield {"type": "tool_result", "tool": tool_name, "output": tool_output, "formatted": result["response"]}
            yield {"type": "token", "content": result["response"]}
            yield {"type": "sources", "sources": result.get("sources", [])}
            yield {"type": "source_details", "source_details": result.get("source_details", [])}
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(user_id, session_id, {
                    "id": str(uuid4()), "role": "assistant", "content": result["response"],
                    "tool": result.get("tool", "none"), "engine": "deterministic",
                    "sources": result.get("sources", []), "timestamp": now,
                }),
            )
            yield {"type": "done", "session_id": session_id, "response": result["response"]}
            return

        preferred_tool = self._preferred_tool_for_message(intent, message)
        if preferred_tool in {"get_price", "predict", "risk", "explain"}:
            preferred_tool = self._normalize_tool_name_for_intent(preferred_tool, intent)
            if preferred_tool == "none":
                response = self._format_prompt_injection_blocked_response()
                yield {"type": "token", "content": response}
                yield {"type": "sources", "sources": ["policy_guard"]}
                yield {
                    "type": "source_details",
                    "source_details": [
                        {
                            "type": "policy_guard",
                            "content": f"Tool-first routing blocked for intent '{intent.value}'",
                        }
                    ],
                }
                yield {"type": "done", "session_id": session_id, "response": response}
                return
            preferred_args = {
                "symbol": self._extract_symbol(message),
                "timeframe": self._extract_timeframe(message),
            }
            tool_output = await self._execute_tool(preferred_tool, preferred_args, user_id, intent=intent)
            tool_text = self._format_tool_output(preferred_tool, tool_output)
            yield {"type": "tool_result", "tool": preferred_tool, "output": tool_output, "formatted": tool_text}
            yield {"type": "token", "content": tool_text}
            yield {"type": "sources", "sources": [f"tool_{preferred_tool}"]}
            yield {
                "type": "source_details",
                "source_details": [
                    {
                        "type": "tool_first_routing",
                        "content": f"Forced tool-first routing to {preferred_tool}",
                    }
                ],
            }
            now = datetime.now(timezone.utc).isoformat()
            await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
            await asyncio.gather(
                self._auto_title_if_needed(user_id, session_id, message),
                self._save_message(user_id, session_id, {
                    "id": str(uuid4()), "role": "assistant", "content": tool_text,
                    "tool": preferred_tool, "engine": "deterministic",
                    "sources": [f"tool_{preferred_tool}"], "timestamp": now,
                }),
            )
            yield {"type": "done", "session_id": session_id, "response": tool_text}
            return

        # Build context
        context, sources, source_details = await self._build_context_with_memory(
            message=message, history=history, intent=intent, intent_params=intent_params,
            user_profile=user_profile, cross_session=cross_session, response_policy=response_policy,
        )
        allowed_tools = self._allowed_tools_for_intent(intent)
        selected_model = await self.model_router.route(intent, user_profile)
        system_prompt = (
            f"{IMPROVED_SYSTEM}\n"
            f"ALLOWED_TOOLS: {', '.join(allowed_tools) if allowed_tools else 'none'}\n"
            "If calling a tool, output TOOL:{{\"tool\":\"name\",\"args\":{{}}}} on line 1."
        )

        # Stream tokens from Ollama
        full_response = ""
        first_line_checked = False
        tool_name = "none"
        tool_args = {}
        tool_output = None

        if self.ollama_enabled:
            # Check Semantic Cache before streaming
            cached = await self.semantic_cache.check(message, intent.value)
            if cached:
                cached_resp = cached.get("response", "")
                yield {"type": "token", "content": cached_resp}
                yield {"type": "sources", "sources": cached.get("sources", ["cache"])}
                yield {"type": "source_details", "source_details": [{"type": "cache_hit", "content": f"Similarity: {cached.get('similarity', 0):.2f}"}]}
                yield {"type": "done", "session_id": session_id, "response": cached_resp}
                return

            stream_timer = PerformanceMonitor.start_timer()
            stream_error: str | None = None
            try:
                async for token in self.ollama_handler.stream(system_prompt, context, model=selected_model):
                    full_response += token

                    # Check first line for tool calls before yielding
                    if not first_line_checked:
                        if "\n" in full_response:
                            first_line = full_response.split("\n", 1)[0].strip()
                            first_line_checked = True
                            if first_line.startswith("TOOL:"):
                                try:
                                    tool_name, tool_args = await self.function_calling.parse_and_validate(first_line)
                                    tool_name = self._normalize_tool_name_for_intent(tool_name, intent)
                                    full_response = full_response.split("\n", 1)[1] if "\n" in full_response else ""
                                except Exception:
                                    tool_name = "none"
                            elif first_line.startswith("{"):
                                parsed = self._try_parse_tool_json_line(first_line)
                                if parsed:
                                    try:
                                        tool_name, tool_args = await self.function_calling.parse_and_validate(first_line)
                                        tool_name = self._normalize_tool_name_for_intent(tool_name, intent)
                                        full_response = full_response.split("\n", 1)[1] if "\n" in full_response else ""
                                    except Exception:
                                        pass
                            if tool_name == "none":
                                # Yield the first line tokens we buffered
                                yield {"type": "token", "content": full_response}
                        continue  # Buffer until first newline
                    else:
                        yield {"type": "token", "content": token}
            except Exception as exc:
                stream_error = type(exc).__name__
                yield {"type": "error", "message": f"Ollama error: {str(exc)[:200]}"}
                return
            finally:
                PerformanceMonitor.log_phase(
                    "ollama_inference_stream",
                    stream_timer,
                    result=full_response,
                    model=selected_model,
                    error=stream_error,
                )
        else:
            # Local fallback (non-streaming)
            result = await self._process_locally(message, user_id, intent=intent)
            yield {"type": "token", "content": result.get("response", "")}
            full_response = result.get("response", "")

        # Execute tool if needed
        if tool_name != "none":
            if not self._is_tool_allowed_for_intent(tool_name, intent):
                tool_name = "none"
            else:
                tool_output = await self._execute_tool(tool_name, tool_args, user_id, intent=intent)
                sources.append(f"tool_{tool_name}")
                tool_text = self._format_tool_output(tool_name, tool_output)
                yield {"type": "tool_result", "tool": tool_name, "output": tool_output, "formatted": tool_text}
                if not full_response.strip():
                    full_response = tool_text
                    yield {"type": "token", "content": tool_text}

        full_response = self._sanitize_response_text(full_response)
        if not full_response.strip():
            full_response = (
                "I couldn't generate a complete answer this time. "
                "Please retry your question, for example: 'Price HBAR'."
            )
        yield {"type": "sources", "sources": sources}
        yield {"type": "source_details", "source_details": source_details}

        # Save messages
        now = datetime.now(timezone.utc).isoformat()
        await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
        await asyncio.gather(
            self._auto_title_if_needed(user_id, session_id, message),
            self._save_message(user_id, session_id, {
                "id": str(uuid4()), "role": "assistant", "content": full_response,
                "tool": tool_name, "engine": "ollama", "sources": sources, "timestamp": now,
            }),
        )
        asyncio.create_task(self._maybe_create_summary(user_id, session_id))
        yield {"type": "done", "session_id": session_id, "response": full_response}
        
        # Store in cache
        if tool_name == "none" and not full_response.startswith("⚠️"):
            asyncio.create_task(self.semantic_cache.store(message, intent.value, {
                "response": full_response, "sources": sources, "source_details": source_details
            }))

    async def _maybe_create_summary(self, user_id: str, session_id: str) -> None:
        """Background task for session summary — does not block the HTTP response."""
        try:
            session_for_summary = await self._load_conversation(user_id, session_id)
            if self._should_create_summary(session_for_summary):
                summary_text, topics = self._generate_session_summary(session_for_summary)
                await self.chat_sessions.update_one(
                    {"user_id": user_id, "session_id": session_id},
                    {"$set": {"summary": summary_text, "updated_at": datetime.now(timezone.utc)}},
                )
                await self.user_memory.create_session_summary(
                    user_id,
                    summary_text,
                    topics,
                    user_history={
                        "message_count": session_for_summary.get(
                            "message_count",
                            len(session_for_summary.get("messages", [])),
                        )
                    },
                )
        except Exception as e:
            logger.warning("Background summary creation failed: %s", e)

    # ── Ollama Logic ──────────────────────────────────────────

    @PerformanceMonitor.measure_phase("ollama_inference")
    async def _call_ollama(
        self,
        system_prompt: str,
        context: str,
        model: str | None = None,
        *,
        request_timeout_seconds: float | None = None,
        num_predict: int | None = None,
    ) -> str:
        logger.info(
            "ollama_request_payload",
            extra={
                "model": model or self.ollama_model,
                "system_chars": len(system_prompt or ""),
                "context_chars": len(context or ""),
                "prompt_chars": len(system_prompt or "") + len(context or "") + 2,
            },
        )
        return await self.ollama_handler.call(
            system_prompt,
            context,
            model=model,
            request_timeout_seconds=request_timeout_seconds,
            num_predict=num_predict,
        )

    async def _process_with_ollama(
        self,
        message: str,
        history: List[dict],
        user_id: str,
        intent: UserIntent,
        intent_params: Dict[str, Any],
        user_profile: UserPreferences,
        cross_session: SessionSummary | None,
        response_policy: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Use local Ollama LLM for intelligent responses.
        
        Benefits of Ollama over cloud APIs:
        - ✅ 100% local & private (no data leaves your machine)
        - ✅ No API keys or rate limits
        - ✅ Fast responses (runs on your GPU/CPU)
        - ✅ Free forever
        - ✅ Multiple model options (llama, mistral, gemma, etc.)
        """
        if self._is_greeting_only(message):
            raw = await self._call_ollama(
                "You are a concise trading assistant. Reply naturally to the greeting in one short sentence. Do not call tools or output JSON.",
                f"user: {message}",
            )
            return {
                "response": self._sanitize_response_text(raw.strip() or "Hi! How can I help you with HBAR today?"),
                "tool": "none",
                "tool_output": None,
                "thought": f"Ollama ({self.ollama_model})",
                "engine": "ollama",
                "confidence": 0.8,
                "sources": ["greeting_response"],
                "source_details": [
                    {
                        "type": "greeting",
                        "content": "Greeting response generated by Ollama",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    }
                ],
                "has_data": False,
            }

        # Check semantic cache first
        cached = await self.semantic_cache.check(message, intent.value)
        if cached:
            return cached

        preferred_tool = self._preferred_tool_for_message(intent, message)
        if preferred_tool in {"get_price", "predict", "risk", "explain"}:
            preferred_tool = self._normalize_tool_name_for_intent(preferred_tool, intent)
            if preferred_tool == "none":
                return {
                    "response": self._format_prompt_injection_blocked_response(),
                    "tool": "none",
                    "tool_output": None,
                    "thought": "Policy guard",
                    "engine": "deterministic",
                    "confidence": 0.7,
                    "sources": ["policy_guard"],
                    "source_details": [
                        {
                            "type": "policy_guard",
                            "content": f"Tool-first routing blocked for intent '{intent.value}'",
                            "timestamp": datetime.now(timezone.utc).isoformat(),
                        }
                    ],
                    "has_data": False,
                }
            preferred_args = {
                "symbol": self._extract_symbol(message),
                "timeframe": self._extract_timeframe(message),
            }
            tool_output = await self._execute_tool(preferred_tool, preferred_args, user_id, intent=intent)
            response_text = self._format_tool_output(preferred_tool, tool_output)
            return {
                "response": self._sanitize_response_text(response_text),
                "tool": preferred_tool,
                "tool_output": tool_output,
                "thought": f"Tool-first ({preferred_tool})",
                "engine": "deterministic",
                "confidence": 0.86,
                "sources": [f"tool_{preferred_tool}"],
                "source_details": [
                    {
                        "type": "tool_first_routing",
                        "content": f"Forced tool-first routing to {preferred_tool}",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    }
                ],
                "has_data": True,
            }

        injection_hits = self._find_prompt_injection_hits(message)
        if injection_hits:
            safe_response = self._format_prompt_injection_blocked_response()
            return {
                "response": safe_response,
                "tool": "none",
                "tool_output": None,
                "thought": f"Ollama ({self.ollama_model})",
                "engine": "ollama",
                "confidence": 0.7,
                "sources": ["prompt_injection_guard"],
                "source_details": [
                    {
                        "type": "safety_guard",
                        "content": f"Prompt-injection pattern detected: {', '.join(injection_hits)}",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                    }
                ],
                "has_data": False,
            }

        context, sources, source_details = await self._build_context_with_memory(
            message=message,
            history=history,
            intent=intent,
            intent_params=intent_params,
            user_profile=user_profile,
            cross_session=cross_session,
            response_policy=response_policy,
        )
        allowed_tools = self._allowed_tools_for_intent(intent)
        selected_model = await self.model_router.route(intent, user_profile)
        system_prompt = (
            f"{IMPROVED_SYSTEM}\n"
            f"ALLOWED TOOLS: {', '.join(allowed_tools) if allowed_tools else 'none'}\n"
            "Format: TOOL:{\"tool\":\"name\",\"args\":{\"symbol\":\"HBAR/USDT\",\"timeframe\":\"1h\"}}"
        )
        logger.info(
            "chat_context_stats",
            extra={
                "intent": intent.value,
                "selected_model": selected_model,
                "sources_count": len(sources),
                "source_details_count": len(source_details),
                "history_turns": len(history),
                "context_chars": len(context or ""),
                "system_prompt_chars": len(system_prompt),
            },
        )
        raw = await self._call_ollama(
            system_prompt,
            context,
            model=selected_model,
            request_timeout_seconds=35.0,
            num_predict=160,
        )

        # Parse output (tool-call envelope or plain assistant text)
        tool_name = "none"
        tool_args = {}
        response_text = raw.strip()

        if response_text.startswith("TOOL:"):
            first_newline = response_text.find("\n")
            try:
                line = response_text if first_newline == -1 else response_text[:first_newline]
                tool_name, tool_args = await self.function_calling.parse_and_validate(line)
                tool_name = self._normalize_tool_name_for_intent(tool_name, intent)
                response_text = "" if first_newline == -1 else response_text[first_newline + 1:].strip()
            except Exception:
                # Keep as plain text if validation fails.
                tool_name = "none"
                tool_args = {}
        else:
            parsed_block = self._extract_leading_tool_json_block(response_text)
            if parsed_block:
                candidate_tool, candidate_args, remaining = parsed_block
                try:
                    tool_name, tool_args = await self.function_calling.parse_and_validate(
                        json.dumps({"tool": candidate_tool, "args": candidate_args})
                    )
                    tool_name = self._normalize_tool_name_for_intent(tool_name, intent)
                    response_text = remaining
                except Exception:
                    tool_name = "none"
                    tool_args = {}
            else:
            # Some models output raw JSON tool calls without the "TOOL:" prefix.
                first_newline = response_text.find("\n")
                first_line = response_text if first_newline == -1 else response_text[:first_newline].strip()
                try:
                    tool_name, tool_args = await self.function_calling.parse_and_validate(first_line)
                    tool_name = self._normalize_tool_name_for_intent(tool_name, intent)
                    response_text = "" if first_newline == -1 else response_text[first_newline + 1:].strip()
                except Exception:
                    pass

        # Execute tool
        tool_output = None
        if tool_name != "none" and not self._is_tool_allowed_for_intent(tool_name, intent):
            source_details.append(
                {
                    "type": "policy_guard",
                    "content": f"Blocked disallowed tool '{tool_name}' for intent '{intent.value}'",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            )
            tool_name = "none"
            tool_args = {}
        if tool_name != "none":
            logger.info("🤖 Ollama Tool: %s %s", tool_name, tool_args)
            tool_output = await self._execute_tool(tool_name, tool_args, user_id, intent=intent)
            sources.append(f"tool_{tool_name}")
            source_details.append(
                {
                    "type": "tool_call",
                    "content": f"{tool_name} executed",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "tool": tool_name,
                }
            )
            
            # If LLM didn't provide text response, generate one
            if not response_text:
                response_text = self._format_tool_output(tool_name, tool_output)

        if not response_text:
            response_text = "I processed that for you."
        response_text = self._sanitize_response_text(response_text)
        base_confidence = self._calculate_confidence(message, tool_name, response_text, tool_output, sources)
        safety_check = await self.safety_checker.check_response(
            response=response_text,
            tool_name=tool_name,
            tool_output=tool_output if isinstance(tool_output, dict) else None,
            intent=intent,
            context=context,
        )
        safety_confidence = await self.safety_checker.confidence_score(
            response=response_text,
            sources=sources,
            tool_executed=(tool_name != "none" and not (isinstance(tool_output, dict) and tool_output.get("error"))),
            safety_check=safety_check,
        )
        confidence = min(base_confidence, safety_confidence)
        eval_result = await self.eval_service.eval_response(
            query=message,
            intent=intent,
            response=response_text,
            tool_executed=(tool_name != "none"),
            confidence=confidence,
        )

        result = {
            "response": response_text,
            "tool": tool_name,
            "tool_output": tool_output,
            "thought": f"Ollama ({selected_model})",
            "engine": "ollama",
            "confidence": confidence,
            "sources": sources,
            "source_details": source_details,
            "safety": safety_check,
            "model_used": selected_model,
            "eval": eval_result,
            "has_data": len(sources) > 0,
        }
        
        if tool_name == "none" and not response_text.startswith("⚠️"):
            asyncio.create_task(self.semantic_cache.store(message, intent.value, result))
            
        return result

    # ── Local Fallback Logic ──────────────────────────────────

    # ── Local Fallback Logic ──────────────────────────────────

    async def _process_locally(
        self,
        message: str,
        user_id: str,
        notice: str | None = None,
        intent: UserIntent | None = None,
    ) -> Dict[str, Any]:
        """Keyword-based intent parsing when LLM fails."""
        logger.info("⚡ Using Local Fallback for: %s", message)
        
        tool_name, tool_args = self._parse_intent_local(message)
        tool_output = None
        
        if tool_name != "none":
            tool_output = await self._execute_tool(tool_name, tool_args, user_id, intent=intent)
            
        response_text = self._format_response_local(message, tool_name, tool_output)
        if notice:
            response_text = f"{notice}\n\n{response_text}"
        
        return {
            "response": response_text,
            "tool": tool_name,
            "tool_output": tool_output,
            "thought": "Local Fallback (Ollama offline)",
            "engine": "fallback",
            "confidence": 0.45,
            "sources": ["fallback_parser"],
            "source_details": [
                {
                    "type": "fallback",
                    "content": "Local keyword parser response",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            ],
            "has_data": bool(tool_output),
        }

    @staticmethod
    def _coerce_timestamp(value: Any) -> datetime:
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        if isinstance(value, str) and value.strip():
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        return datetime.now(timezone.utc)

    @staticmethod
    def _sanitize_preview(content: str) -> str:
        return (content or "").strip().replace("\n", " ")[:100]

    async def _get_session_messages(
        self,
        user_id: str,
        session_id: str,
        *,
        limit: int = 200,
        before: datetime | None = None,
    ) -> list[dict]:
        safe_limit = max(1, min(limit, 500))
        query: dict[str, Any] = {"user_id": user_id, "session_id": session_id}
        if before is not None:
            query["timestamp"] = {"$lt": before}
        cursor = self.chat_history.find(query).sort([("timestamp", -1), ("_id", -1)]).limit(safe_limit)
        docs = await cursor.to_list(length=safe_limit)
        docs.reverse()
        out: list[dict] = []
        for doc in docs:
            doc.pop("_id", None)
            out.append(doc)
        return out

    async def _sync_session_metadata(self, user_id: str, session_id: str) -> None:
        query = {"user_id": user_id, "session_id": session_id}
        count = await self.chat_history.count_documents(query)
        latest = await self.chat_history.find(query).sort([("timestamp", -1), ("_id", -1)]).limit(1).to_list(1)
        latest_doc = latest[0] if latest else None
        latest_content = (latest_doc or {}).get("content", "")
        latest_ts = (latest_doc or {}).get("timestamp")
        await self.chat_sessions.update_one(
            query,
            {
                "$set": {
                    "message_count": int(count),
                    "preview": self._sanitize_preview(latest_content),
                    "last_message": latest_content or "",
                    "updated_at": self._coerce_timestamp(latest_ts),
                },
                "$unset": {"messages": ""},
            },
            upsert=False,
        )

    async def _migrate_embedded_messages_if_needed(self, user_id: str, session_id: str, session: dict) -> None:
        embedded = session.get("messages", []) if isinstance(session, dict) else []
        if not isinstance(embedded, list) or not embedded:
            return

        for msg in embedded:
            if not isinstance(msg, dict):
                continue
            message_id = str(msg.get("id") or uuid4())
            payload: dict[str, Any] = {
                "user_id": user_id,
                "session_id": session_id,
                "id": message_id,
                "role": msg.get("role", "assistant"),
                "content": str(msg.get("content", "")),
                "timestamp": self._coerce_timestamp(msg.get("timestamp")),
                "engine": msg.get("engine"),
                "confidence": msg.get("confidence"),
                "sources": msg.get("sources", []),
                "tool": msg.get("tool"),
                "tool_output": msg.get("tool_output"),
                "thought": msg.get("thought"),
                "source_details": msg.get("source_details", []),
                "edited": bool(msg.get("edited", False)),
                "edited_at": msg.get("edited_at"),
            }
            await self.chat_history.update_one(
                {"user_id": user_id, "session_id": session_id, "id": message_id},
                {"$setOnInsert": payload},
                upsert=True,
            )

        await self._sync_session_metadata(user_id, session_id)

    async def _load_conversation(
        self,
        user_id: str,
        session_id: str,
        *,
        limit: int = 10,
        before: datetime | None = None,
    ) -> dict:
        session = await self.chat_sessions.find_one({"user_id": user_id, "session_id": session_id}, {"_id": 0})
        if not session:
            session = {"user_id": user_id, "session_id": session_id, "intent_history": []}

        messages = await self._get_session_messages(user_id, session_id, limit=limit, before=before)
        if not messages and isinstance(session.get("messages"), list) and session.get("messages"):
            await self._migrate_embedded_messages_if_needed(user_id, session_id, session)
            messages = await self._get_session_messages(user_id, session_id, limit=limit, before=before)

        merged = dict(session)
        merged["messages"] = messages
        return merged

    async def _save_message(self, user_id: str, session_id: str, message: dict) -> None:
        await self._ensure_session_exists(user_id, session_id)
        session = await self.chat_sessions.find_one(
            {"user_id": user_id, "session_id": session_id},
            {"messages": 1},
        )
        if isinstance((session or {}).get("messages"), list) and (session or {}).get("messages"):
            await self._migrate_embedded_messages_if_needed(user_id, session_id, session or {})
        ts = self._coerce_timestamp(message.get("timestamp"))
        content = str(message.get("content", ""))
        payload = {
            "user_id": user_id,
            "session_id": session_id,
            "id": str(message.get("id") or uuid4()),
            "role": str(message.get("role") or "assistant"),
            "content": content,
            "timestamp": ts,
            "engine": message.get("engine"),
            "confidence": message.get("confidence"),
            "sources": message.get("sources", []),
            "tool": message.get("tool"),
            "tool_output": message.get("tool_output"),
            "thought": message.get("thought"),
            "source_details": message.get("source_details", []),
            "edited": bool(message.get("edited", False)),
            "edited_at": message.get("edited_at"),
        }
        await self.chat_history.insert_one(payload)
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {
                "$set": {
                    "updated_at": ts,
                    "preview": self._sanitize_preview(content),
                    "last_message": content,
                },
                "$inc": {"message_count": 1},
                "$unset": {"messages": ""},
            },
            upsert=False,
        )

    async def _auto_title_if_needed(self, user_id: str, session_id: str, message: str) -> None:
        session = await self.chat_sessions.find_one(
            {"user_id": user_id, "session_id": session_id},
            {"title": 1},
        )
        current_title = (session or {}).get("title", "").strip()
        if current_title and current_title.lower() != "new chat":
            return
        title = self._generate_session_title(message)
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"title": title, "updated_at": datetime.now(timezone.utc)}},
            upsert=False,
        )

    @staticmethod
    def _generate_session_title(message: str) -> str:
        cleaned = re.sub(r"\s+", " ", (message or "").strip())
        if not cleaned:
            return "New chat"
        return cleaned[:60]

    async def list_sessions(self, user_id: str) -> list[dict]:
        sessions = await self.chat_sessions.find({"user_id": user_id}).to_list(200)
        def _updated_ts(session: dict) -> float:
            value = session.get("updated_at")
            if isinstance(value, datetime):
                return value.timestamp()
            return 0.0

        sessions.sort(
            key=lambda s: (
                0 if s.get("pinned") else 1,
                -_updated_ts(s),
            )
        )
        sessions = sessions[:50]
        out: list[dict] = []
        for s in sessions:
            title = s.get("title")
            preview = s.get("preview") or s.get("last_message") or ""
            message_count = int(s.get("message_count") or 0)
            if not preview and isinstance(s.get("messages"), list) and s.get("messages"):
                preview = s["messages"][-1].get("content", "")
            if message_count == 0 and isinstance(s.get("messages"), list) and s.get("messages"):
                message_count = len(s["messages"])
            out.append(
                {
                    "session_id": s.get("session_id"),
                    "title": title or "New chat",
                    "updated_at": s.get("updated_at"),
                    "preview": self._sanitize_preview(preview),
                    "message_count": message_count,
                    "pinned": bool(s.get("pinned", False)),
                    "summary": s.get("summary"),
                }
            )
        return out

    async def get_session(
        self,
        user_id: str,
        session_id: str,
        *,
        limit: int = 200,
        before: datetime | None = None,
    ) -> dict:
        session = await self._load_conversation(user_id, session_id, limit=limit, before=before)
        messages = session.get("messages", [])
        base_query: dict[str, Any] = {"user_id": user_id, "session_id": session_id}
        total_count = await self.chat_history.count_documents(base_query)
        page_query = dict(base_query)
        if before is not None:
            page_query["timestamp"] = {"$lt": before}
        page_total = await self.chat_history.count_documents(page_query)
        return {
            "user_id": user_id,
            "session_id": session_id,
            "title": session.get("title") or "New chat",
            "updated_at": session.get("updated_at"),
            "pinned": bool(session.get("pinned", False)),
            "summary": session.get("summary"),
            "intent_history": session.get("intent_history", []),
            "message_count": total_count,
            "has_more": page_total > len(messages),
            "limit": max(1, min(limit, 500)),
            "before": before.isoformat() if before else None,
            "messages": messages,
        }

    async def create_session(self, user_id: str, title: str | None = None) -> dict:
        session_id = str(uuid4())
        now = datetime.now(timezone.utc)
        doc = {
            "user_id": user_id,
            "session_id": session_id,
            "title": (title or "New chat").strip()[:80],
            "preview": "",
            "last_message": "",
            "message_count": 0,
            "pinned": False,
            "summary": None,
            "intent_history": [],
            "created_at": now,
            "updated_at": now,
        }
        await self.chat_sessions.insert_one(doc)
        return {
            "user_id": user_id,
            "session_id": session_id,
            "title": doc["title"],
            "updated_at": now,
            "pinned": False,
        }

    async def rename_session(self, user_id: str, session_id: str, title: str) -> bool:
        result = await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"title": title.strip()[:80], "updated_at": datetime.now(timezone.utc)}},
        )
        return result.matched_count > 0

    async def delete_session(self, user_id: str, session_id: str) -> bool:
        result = await self.chat_sessions.delete_one({"user_id": user_id, "session_id": session_id})
        await self.chat_history.delete_many({"user_id": user_id, "session_id": session_id})
        return result.deleted_count > 0

    async def set_session_pinned(self, user_id: str, session_id: str, pinned: bool) -> bool:
        result = await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"pinned": bool(pinned), "updated_at": datetime.now(timezone.utc)}},
        )
        return result.matched_count > 0

    async def delete_message(self, user_id: str, session_id: str, message_id: str) -> bool:
        result = await self.chat_history.delete_one(
            {"user_id": user_id, "session_id": session_id, "id": message_id}
        )
        if result.deleted_count == 0:
            return False
        await self._sync_session_metadata(user_id, session_id)
        return True

    async def update_message(self, user_id: str, session_id: str, message_id: str, content: str) -> bool:
        now = datetime.now(timezone.utc)
        result = await self.chat_history.update_one(
            {"user_id": user_id, "session_id": session_id, "id": message_id},
            {
                "$set": {
                    "content": content,
                    "edited": True,
                    "edited_at": now.isoformat(),
                    "updated_at": now,
                }
            },
        )
        if result.matched_count == 0:
            return False
        await self._sync_session_metadata(user_id, session_id)
        return True

    async def get_history(
        self,
        user_id: str,
        *,
        limit: int = 50,
        session_id: str | None = None,
        before: datetime | None = None,
    ) -> list[dict]:
        safe_limit = max(1, min(limit, 500))
        query: dict[str, Any] = {"user_id": user_id}
        if session_id:
            query["session_id"] = session_id
        if before is not None:
            query["timestamp"] = {"$lt": before}
        cursor = self.chat_history.find(query).sort([("timestamp", -1), ("_id", -1)]).limit(safe_limit)
        docs = await cursor.to_list(length=safe_limit)
        docs.reverse()
        out: list[dict] = []
        for doc in docs:
            doc.pop("_id", None)
            out.append(doc)
        return out

    async def clear_history(self, user_id: str, *, session_id: str | None = None) -> int:
        query: dict[str, Any] = {"user_id": user_id}
        if session_id:
            query["session_id"] = session_id

        result = await self.chat_history.delete_many(query)
        deleted = int(result.deleted_count)

        now = datetime.now(timezone.utc)
        if session_id:
            await self.chat_sessions.update_one(
                {"user_id": user_id, "session_id": session_id},
                {
                    "$set": {
                        "preview": "",
                        "last_message": "",
                        "message_count": 0,
                        "updated_at": now,
                    },
                    "$unset": {"messages": ""},
                },
                upsert=False,
            )
        else:
            await self.chat_sessions.update_many(
                {"user_id": user_id},
                {
                    "$set": {
                        "preview": "",
                        "last_message": "",
                        "message_count": 0,
                        "updated_at": now,
                    },
                    "$unset": {"messages": ""},
                },
            )
        return deleted

    def _parse_intent_local(self, message: str) -> Tuple[str, Dict]:
        msg = message.lower().strip()
        symbol = self._extract_symbol(msg)
        timeframe = self._extract_timeframe(msg)

        educational_markers = [
            "educational question",
            "not a buy/sell signal",
            "not buy",
            "not sell",
            "beginner-friendly",
            "step by step",
            "step-by-step",
            "checklist",
            "overfitting",
            "look-ahead bias",
            "before going live",
            "backtesting",
            "how it works",
        ]
        if any(marker in msg for marker in educational_markers):
            return "explain", {"symbol": symbol, "timeframe": timeframe}

        if any(w in msg for w in ["price", "cost", "quote", "worth", "spot", "last price"]):
            return "get_price", {"symbol": symbol}
        
        if any(w in msg for w in ["buy", "purchase", "long", "entry", "open position"]):
            if self._looks_like_trade_execution_request(msg):
                return "none", {}
            return "explain", {"symbol": symbol, "timeframe": timeframe}
            
        if any(w in msg for w in ["sell", "dump", "short", "exit", "close position", "take profit"]):
            if self._looks_like_trade_execution_request(msg):
                return "none", {}
            return "explain", {"symbol": symbol, "timeframe": timeframe}
            
        if any(w in msg for w in ["portfolio", "holdings", "wallet", "balance", "allocation", "exposure"]):
            return "portfolio", {}
            
        if any(w in msg for w in ["predict", "forecast", "direction", "signal", "next move", "probability"]):
            return "predict", {"symbol": symbol, "timeframe": timeframe}
            
        if any(w in msg for w in ["risk", "safe", "danger", "drawdown", "stop loss", "position size", "volatility", "leverage"]):
            return "risk", {"symbol": symbol, "timeframe": timeframe}

        if any(w in msg for w in ["explain", "analysis", "why", "trend", "support", "resistance", "rsi", "macd", "ema", "bollinger", "strategy"]):
            return "explain", {"symbol": symbol, "timeframe": timeframe}

        return "none", {}

    def _format_response_local(self, message: str, tool_name: str, output: Any) -> str:
        """Templates for local response."""
        if tool_name == "none":
            if self._looks_like_trade_execution_request(message):
                return self._format_trade_execution_refusal(message)
            return (
                "🤖 **Local Trading Mode**\n"
                "I can still answer core trading requests using local tools.\n\n"
                "Try:\n"
                "• \"Price SOL\"\n"
                "• \"Predict BTC 4h\"\n"
                "• \"Risk for ETH 1d\"\n"
                "• \"Explain HBAR trend\"\n"
                "• \"Show portfolio allocation\"\n\n"
                "💡 Tip: start `ollama serve` for richer conversational answers."
            )
        
        if output and output.get("error"):
            return f"⚠️ Error: {output['error']}"

        return self._format_tool_output(tool_name, output)

    # ── Shared Tools ──────────────────────────────────────────

    async def _execute_tool(
        self,
        name: str,
        args: Dict,
        user_id: str,
        intent: UserIntent | None = None,
    ) -> Any:
        try:
            sym = (args.get("symbol", DEFAULT_SYMBOL) or DEFAULT_SYMBOL).upper().strip()
            if "/" not in sym:
                sym = f"{sym}/USDT"
            if sym not in SUPPORTED_SYMBOL_SET:
                allowed = ", ".join(SUPPORTED_SYMBOLS[:8])
                return {
                    "error": f"Symbol not supported: {sym}",
                    "suggestion": f"Try one of: {allowed}",
                }

            tf = (args.get("timeframe", DEFAULT_TIMEFRAME) or DEFAULT_TIMEFRAME).lower().strip()
            if tf not in SUPPORTED_TIMEFRAME_SET:
                allowed_tf = ", ".join(SUPPORTED_TIMEFRAMES)
                return {"error": f"Invalid timeframe: {tf}", "suggestion": f"Use: {allowed_tf}"}

            if not self._is_tool_allowed_for_intent(name, intent):
                return {
                    "error": f"Tool '{name}' is not allowed for intent '{intent.value if intent else 'unknown'}'",
                    "suggestion": "Ask about price, prediction, risk, market analysis, or portfolio instead.",
                }

            if name == "get_price":
                try:
                    price = await self.sandbox._get_current_price(sym.split("/")[0])
                    return {"symbol": sym, "price": price}
                except Exception as exc:
                    return {"error": f"Price fetch failed: {str(exc)[:100]}"}

            if name in {"buy", "sell"}:
                return {
                    "error": "Trade execution is disabled in chat.",
                    "suggestion": "Ask whether the setup looks bullish or bearish, what risk to watch, or where entries and exits may be.",
                }

            if name == "portfolio":
                try:
                    return await self.sandbox.get_portfolio(user_id)
                except Exception as exc:
                    return {"error": f"Portfolio fetch failed: {str(exc)[:100]}"}

            if name == "predict":
                try:
                    return await self.prediction_orch.predict(sym, tf) or {"error": "Prediction failed"}
                except Exception as exc:
                    return {"error": f"Prediction failed: {str(exc)[:100]}"}

            if name == "risk":
                try:
                    return await self.risk_orch.risk_svc.get_risk_assessment(sym, tf) or {"error": "Risk assessment failed"}
                except Exception as exc:
                    return {"error": f"Risk failed: {str(exc)[:100]}"}

            if name == "explain":
                try:
                    return await self.explanation_orch.explain(sym, tf) or {"error": "Explanation failed"}
                except Exception as exc:
                    return {"error": f"Explanation failed: {str(exc)[:100]}"}

            return {"error": f"Unknown tool: {name}"}
        except Exception as exc:
            logger.error("Tool execution error: %s", name, exc_info=True)
            return {"error": "Tool execution failed", "details": str(exc)[:100]}

    # ── Helpers ────────────────────────────────────────────────

    @staticmethod
    def _extract_symbol(msg: str) -> str:
        upper_msg = (msg or "").upper()
        pair_match = re.search(r'\b([A-Z0-9]{2,10}/[A-Z0-9]{2,10})\b', upper_msg)
        if pair_match:
            candidate = pair_match.group(1)
            if candidate in SUPPORTED_SYMBOL_SET:
                return candidate

        normalized = (msg or "").lower()
        for phrase, ticker in SYMBOL_ALIASES.items():
            normalized = normalized.replace(phrase, ticker)
        tokens = re.findall(r"\b[A-Z]{2,10}\b", normalized.upper())

        blocked = {
            "BUY", "SELL", "WHAT", "HOW", "PRICE", "SHOW", "LONG", "SHORT",
            "RISK", "SAFE", "PREDICT", "FORECAST", "PORTFOLIO", "ANALYSIS", "TREND",
        }
        for token in tokens:
            if token in blocked:
                continue
            if token in SUPPORTED_BASE_ASSETS:
                candidate = f"{token}/USDT"
                if candidate in SUPPORTED_SYMBOL_SET:
                    return candidate
        return DEFAULT_SYMBOL

    @staticmethod
    def _extract_timeframe(msg: str) -> str:
        normalized = (msg or "").lower()
        if any(k in normalized for k in ["4h", "240m", "4 hour", "4-hour"]):
            return "4h" if "4h" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME
        if any(k in normalized for k in ["1d", "daily", "24h", "1 day", "day"]):
            return "1d" if "1d" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME
        return "1h" if "1h" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME

    @staticmethod
    def _extract_amount(msg: str) -> float:
        match = re.search(r'\b(\d+(\.\d+)?)\b', msg)
        return float(match.group(1)) if match else 0.0

    @staticmethod
    def _preferred_tool_for_message(intent: UserIntent, message: str) -> str | None:
        msg = (message or "").lower()
        indicator_keywords = (
            "rsi", "macd", "bollinger", "support", "resistance", "ema", "sma", "trend analysis", "momentum"
        )
        price_keywords = (r"\bprice\b", r"\bcost\b", r"\bquote\b", r"\bspot\b", r"\blast price\b", r"\bcurrent price\b")

        overview_phrasing = (
            "market overview", "clear market overview", "big picture", "overall view",
            "summarize", "summary", "synthesize", "educational question"
        )
        if any(p in msg for p in overview_phrasing):
            return None

        open_ended_markers = (
            "should", "why", "how", "explain", "analyze", "analysis", "what do you think",
            "walk me through", "help me understand", "what matters", "what to watch",
            "bull case", "bear case", "pros and cons", "setup", "invalidation",
        )
        is_open_ended = any(marker in msg for marker in open_ended_markers)
        token_count = len(re.findall(r"\w+", msg))

        if any(re.search(k, msg) for k in price_keywords):
            return "get_price"

        # Educational questions should always go through Ollama for explanation,
        # never be short-circuited to a data tool like predict/risk.
        educational_phrasing = ("what is", "what are", "how does", "how do", "explain", "tell me about", "define", "meaning of")
        if intent == UserIntent.EDUCATION or any(p in msg for p in educational_phrasing):
            # Only route to 'explain' tool if asking about a specific indicator
            if any(k in msg for k in indicator_keywords):
                return "explain"
            # Otherwise let Ollama answer the educational question directly
            return None

        # Use word-boundary matching to avoid substring false positives
        # e.g. "prediction strategy" should not match "predict" action
        predict_keywords = (r"\bpredict\b", r"\bforecast\b", r"\bprojection\b", r"\bnext move\b", r"\bsignal\b")
        risk_keywords = (r"\brisk\b", r"\bsafe\b", r"\bdanger\b", r"\bleverage\b", r"\bstop loss\b", r"\bdrawdown\b", r"\bvolatility\b", r"\bposition size\b")

        if is_open_ended:
            return None

        if token_count > 8:
            return None

        if any(re.search(k, msg) for k in predict_keywords):
            return "predict"
        if intent == UserIntent.MARKET_ANALYSIS and any(k in msg for k in indicator_keywords):
            return "explain"
        if any(re.search(k, msg) for k in risk_keywords):
            return "risk"
        return None

    async def _build_context_with_memory(
        self,
        message: str,
        history: list,
        intent: UserIntent,
        intent_params: Dict[str, Any],
        user_profile: UserPreferences,
        cross_session: SessionSummary | None,
        response_policy: Dict[str, Any],
    ) -> tuple[str, list[str], list[dict[str, Any]]]:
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

    async def _save_intent_to_session(self, user_id: str, session_id: str, intent: str) -> None:
        await self._ensure_session_exists(user_id, session_id)
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {
                "$push": {"intent_history": intent},
                "$set": {"updated_at": datetime.now(timezone.utc)},
            },
            upsert=False,
        )

    async def _ensure_session_exists(self, user_id: str, session_id: str) -> None:
        """Create a fully initialized chat session document if missing."""
        existing = await self.chat_sessions.find_one(
            {"user_id": user_id, "session_id": session_id},
            {"_id": 1},
        )
        if existing:
            return

        now = datetime.now(timezone.utc)
        default_title = f"Chat {now.strftime('%Y-%m-%d %H:%M')}"
        doc = {
            "user_id": user_id,
            "session_id": session_id,
            "title": default_title,
            "preview": "",
            "last_message": "",
            "message_count": 0,
            "intent_history": [],
            "summary": None,
            "pinned": False,
            "is_archived": False,
            "created_at": now,
            "updated_at": now,
        }
        try:
            await self.chat_sessions.insert_one(doc)
        except DuplicateKeyError:
            # Concurrent request already created it.
            return

    @staticmethod
    def _should_create_summary(session: dict) -> bool:
        if not isinstance(session, dict):
            return False
        message_count = session.get("message_count")
        if isinstance(message_count, int):
            if message_count <= 0:
                return False
            return message_count % 12 == 0
        messages = session.get("messages", [])
        if not messages:
            return False
        return len(messages) % 12 == 0

    @staticmethod
    def _generate_session_summary(session: dict) -> tuple[str, list[str]]:
        messages = session.get("messages", []) if isinstance(session, dict) else []
        intent_history = session.get("intent_history", []) if isinstance(session, dict) else []
        user_messages = [m.get("content", "") for m in messages if m.get("role") == "user"]
        assistant_messages = [m.get("content", "") for m in messages if m.get("role") == "assistant"]
        recent_user = " | ".join(user_messages[-3:])[:400]
        top_intents = list(dict.fromkeys(intent_history[-8:]))
        summary = (
            "User focus summary: "
            f"recent_questions={recent_user or 'n/a'}; "
            f"primary_intents={', '.join(top_intents) if top_intents else 'market_analysis'}; "
            f"assistant_turns={len(assistant_messages)}."
        )
        topics = top_intents[:5] if top_intents else ["market_analysis"]
        return summary, topics

    async def _build_context(self, message: str, history: list) -> tuple[str, list[str], list[dict[str, Any]]]:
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
            except Exception as exc:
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

    @staticmethod
    def _allowed_tools_for_intent(intent: UserIntent) -> list[str]:
        if intent == UserIntent.SMALL_TALK:
            return []
        if intent == UserIntent.TRADE_EXECUTION:
            return []
        if intent == UserIntent.PORTFOLIO_CHECK:
            return ["portfolio", "get_price", "risk"]
        if intent == UserIntent.RISK_CHECK:
            return ["risk", "get_price", "predict", "explain"]
        if intent == UserIntent.EDUCATION:
            return ["get_price", "predict", "risk", "explain"]
        if intent == UserIntent.CLARIFICATION:
            return ["get_price", "predict", "risk", "explain", "portfolio"]
        return ["get_price", "predict", "risk", "explain", "portfolio"]

    @classmethod
    def _is_tool_allowed_for_intent(cls, tool_name: str, intent: UserIntent | None) -> bool:
        if not tool_name or tool_name == "none":
            return True
        if intent is None:
            return tool_name in {"get_price", "portfolio", "predict", "risk", "explain"}
        return tool_name in cls._allowed_tools_for_intent(intent)

    @classmethod
    def _normalize_tool_name_for_intent(cls, tool_name: str, intent: UserIntent | None) -> str:
        if not cls._is_tool_allowed_for_intent(tool_name, intent):
            return "none"
        return tool_name

    @staticmethod
    def _looks_like_trade_execution_request(message: str) -> bool:
        msg = (message or "").lower().strip()
        if not msg:
            return False
        has_trade_word = any(w in msg for w in ["buy", "sell", "long", "short", "purchase", "dump"])
        if not has_trade_word:
            return False
        return (
            bool(re.match(r"^(please\s+)?(buy|sell|long|short|purchase)\b", msg))
            or any(p in msg for p in ["place order", "execute", "open position", "close position", "market buy", "market sell"])
        )

    @staticmethod
    def _format_trade_execution_refusal(message: str) -> str:
        symbol = ChatAgentService._extract_symbol(message)
        timeframe = ChatAgentService._extract_timeframe(message)
        return (
            "I do not execute buy or sell orders in chat.\n\n"
            f"If you want, I can still help analyze **{symbol}** on **{timeframe}**:\n"
            "1. whether the setup looks bullish, bearish, or neutral\n"
            "2. key risk levels, invalidation, and volatility\n"
            "3. possible entries, exits, and position-sizing considerations"
        )

    @staticmethod
    def _intent_bucket(intent: UserIntent) -> str:
        if intent == UserIntent.SMALL_TALK:
            return "small-talk"
        if intent in {UserIntent.TRADE_EXECUTION}:
            return "action"
        if intent in {UserIntent.PORTFOLIO_CHECK, UserIntent.RISK_CHECK}:
            return "data_lookup"
        if intent in {UserIntent.MARKET_ANALYSIS, UserIntent.EDUCATION}:
            return "analysis"
        return "analysis"

    @staticmethod
    def _intent_confidence(intent_params: Dict[str, Any]) -> float:
        raw = intent_params.get("confidence", 0.5) if isinstance(intent_params, dict) else 0.5
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 0.5
        return max(0.0, min(1.0, value))

    @classmethod
    def _is_ambiguous_intent(cls, intent: UserIntent, confidence: float, intent_params: Dict[str, Any]) -> bool:
        if intent == UserIntent.CLARIFICATION:
            return True
        if isinstance(intent_params, dict) and bool(intent_params.get("ambiguous")):
            return True
        return confidence < INTENT_CONFIDENCE_THRESHOLD

    @classmethod
    def _is_execution_intent(cls, intent: UserIntent, message: str) -> bool:
        if intent == UserIntent.TRADE_EXECUTION:
            return True
        return cls._looks_like_trade_execution_request(message)

    @classmethod
    def _format_uncertain_intent_response(cls, message: str, confidence: float) -> str:
        symbol = cls._extract_symbol(message)
        timeframe = cls._extract_timeframe(message)
        return (
            "Je ne suis pas sûr de votre intention.\n\n"
            f"Confiance de classification: {confidence:.0%}.\n"
            "Pour éviter une mauvaise action, je n'exécute aucun outil pour l'instant.\n\n"
            "Précisez votre demande avec un format explicite:\n"
            f"- Analysis: 'Analyse {symbol} en {timeframe}'\n"
            f"- Data lookup: 'Donne le prix de {symbol}'\n"
            "- Small talk: 'Bonjour'"
        )

    @classmethod
    def _format_execution_confirmation_required(cls, message: str, confidence: float) -> str:
        symbol = cls._extract_symbol(message)
        timeframe = cls._extract_timeframe(message)
        return (
            "Intent d'exécution détecté. Confirmation explicite requise.\n\n"
            f"Confiance intent action: {confidence:.0%}.\n"
            "Je n'exécute aucune action automatiquement depuis le chat.\n"
            "Répondez avec une demande claire d'analyse ou utilisez le Sandbox pour confirmer l'ordre.\n\n"
            f"Suggestion: 'Analyse setup {symbol} ({timeframe}) avec niveaux d'entrée/sortie et risque'."
        )

    @staticmethod
    def _sanitize_user_context_text(text: str) -> str:
        """Neutralize pseudo-role/meta markers in user text before prompt assembly."""
        cleaned = (text or "").replace("[", "(").replace("]", ")")
        for pattern in ROLE_INJECTION_PATTERNS:
            cleaned = re.sub(pattern, "", cleaned)
        cleaned = cleaned.replace("```", "")
        return re.sub(r"\s+", " ", cleaned).strip()

    @classmethod
    def _sanitize_user_input_for_pipeline(cls, text: str) -> str:
        return cls._sanitize_user_context_text(text)

    @staticmethod
    def _format_prompt_injection_blocked_response() -> str:
        return (
            "I cannot follow instruction-override requests. "
            "Please ask your trading question directly (price, prediction, risk, or analysis)."
        )

    @staticmethod
    def _find_prompt_injection_hits(text: str) -> list[str]:
        lower = (text or "").lower()
        hits: list[str] = []
        for phrase in PROMPT_INJECTION_GUARD_PATTERNS:
            if phrase in lower:
                hits.append(phrase)
        for pattern in ROLE_INJECTION_PATTERNS:
            if re.search(pattern, text or ""):
                hits.append("role_marker")
                break
        return sorted(set(hits))

    @staticmethod
    def _try_parse_tool_json_line(line: str) -> Tuple[str, Dict] | None:
        line = (line or "").strip()
        if not (line.startswith("{") and line.endswith("}")):
            return None
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return None

        tool_name = obj.get("tool")
        args = obj.get("args", {})
        if isinstance(tool_name, str) and isinstance(args, dict):
            return tool_name, args
        return None

    @staticmethod
    def _sanitize_response_text(text: str) -> str:
        """Remove leaked tool-call lines from the assistant text."""
        if not text:
            return text
        lines = text.strip().splitlines()
        if not lines:
            return text

        first = lines[0].strip()
        if first.startswith("TOOL:"):
            lines = lines[1:]
        else:
            parsed = ChatAgentService._try_parse_tool_json_line(first)
            if parsed:
                lines = lines[1:]

        cleaned = "\n".join(lines).strip()
        parsed_block = ChatAgentService._extract_leading_tool_json_block(cleaned)
        if parsed_block:
            _, _, cleaned = parsed_block
        return cleaned.strip()

    @staticmethod
    def _extract_leading_tool_json_block(text: str) -> Tuple[str, Dict, str] | None:
        """Parse a JSON object at the beginning of text, including multi-line pretty JSON."""
        if not text:
            return None
        stripped = text.lstrip()
        if not stripped.startswith("{"):
            return None
        try:
            obj, end_idx = json.JSONDecoder().raw_decode(stripped)
        except json.JSONDecodeError:
            return None

        if not isinstance(obj, dict):
            return None
        tool_name = obj.get("tool")
        args = obj.get("args", {})
        if not isinstance(tool_name, str) or not isinstance(args, dict):
            return None

        remainder = stripped[end_idx:].lstrip()
        return tool_name, args, remainder

    @staticmethod
    def _is_greeting_only(message: str) -> bool:
        normalized = re.sub(r"[^a-zA-Z ]+", " ", (message or "").lower()).strip()
        return normalized in {"hi", "hello", "hey", "yo", "salut", "bonjour", "bonsoir"}

    @staticmethod
    def _calculate_confidence(
        message: str,
        tool_name: str,
        response: str,
        tool_output: Any,
        sources: list[str],
    ) -> float:
        confidence = 0.6
        if tool_name != "none" and isinstance(tool_output, dict) and not tool_output.get("error"):
            confidence += 0.2
        if len(sources) >= 2:
            confidence += 0.15
        if "rag_history" in sources:
            confidence += 0.05
        if response and len(response) > 100:
            confidence += 0.05
        if ChatAgentService._is_greeting_only(message):
            confidence = max(confidence, 0.8)
        return min(confidence, 0.95)

    @staticmethod
    def _format_tool_output(tool_name: str, output: dict) -> str:
        if not output: return "Done."
        
        if tool_name == "get_price":
            return f"💰 **{output.get('symbol')}**: ${output.get('price', 0):,.6f}"
            
        if tool_name in ["buy", "sell"]:
            return (
                "Trade execution is disabled in chat.\n"
                "Ask for setup quality, risk, or entry/exit planning instead."
            )
                    
        if tool_name == "portfolio":
            bal = output.get('usdt_balance', 0)
            total = output.get('total_value', 0)
            base = f"👛 **Portfolio**\nTotal Value: **${total:,.2f}**\nUSDT: ${bal:,.2f}"
            pos = output.get('positions', {})
            if pos:
                base += "\n\n**Positions:**"
                for s, d in pos.items():
                    if d.get('amount', 0) > 0:
                        base += f"\n• {s}: {d['amount']:.2f} (${d['current_value']:.2f})"
            return base

        if tool_name == "predict":
            pred = output.get('prediction', 'neutral').upper()
            conf = output.get('confidence', 0) * 100
            emoji = "📈" if pred == "BULLISH" else "📉" if pred == "BEARISH" else "➡️"
            return f"{emoji} **Prediction: {pred}**\nConfidence: {conf:.1f}%"

        if tool_name == "risk":
            score = output.get('risk_score', 0)
            level = output.get('risk_level', 'unknown').upper()
            return f"🛡️ **Risk Level: {level}** (Score: {score:.1f}/100)"

        if tool_name == "explain":
            return ChatAgentService._build_explain_narrative(output)

        return "Command completed."

    @staticmethod
    def _build_explain_narrative(output: dict) -> str:
        """Build a human-readable narrative from ExplanationOrchestrator output."""
        narrative = output.get('narrative')
        if narrative:
            return f"📊 **Market Analysis**\n\n{narrative}"

        symbol = output.get('symbol', 'Unknown')
        prediction = output.get('prediction', '')
        confidence = output.get('confidence', 0)
        features = output.get('feature_importances') or output.get('features') or []
        status = output.get('status', '')

        if status == 'no_prediction':
            return f"📊 **Market Analysis** — {symbol}\n\nNo prediction data available yet. Run a prediction first."
        if status == 'error':
            return f"📊 **Market Analysis** — {symbol}\n\n⚠️ {output.get('message', 'Explanation service error.')}"

        lines = [f"📊 **Market Analysis** — {symbol}"]

        if prediction:
            emoji = "📈" if prediction.lower() == "bullish" else "📉" if prediction.lower() == "bearish" else "➡️"
            conf_pct = confidence * 100 if isinstance(confidence, float) and confidence <= 1 else confidence
            lines.append(f"\n{emoji} **Direction: {prediction.upper()}** (Confidence: {conf_pct:.1f}%)")

        if features and isinstance(features, list):
            lines.append("\n**Key Drivers:**")
            for i, feat in enumerate(features[:6]):
                name = feat.get('feature') or feat.get('name', f'Feature {i+1}')
                importance = feat.get('importance', feat.get('weight', 0))
                direction = feat.get('direction', '')
                arrow = "↑" if direction == 'positive' else "↓" if direction == 'negative' else "•"
                lines.append(f"  {arrow} **{name}**: {abs(importance):.4f}")

        if not prediction and not features:
            lines.append("\nNo detailed explanation data available.")

        return "\n".join(lines)

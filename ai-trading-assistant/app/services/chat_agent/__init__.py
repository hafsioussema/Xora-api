import structlog
import asyncio
from datetime import datetime, timezone
from uuid import uuid4
from typing import List, Dict, Any, Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.services.sandbox import SandboxService
from app.services.orchestrators import PredictionOrchestrator, RiskOrchestrator, ExplanationOrchestrator
from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService
from app.services.rag_context_assembler import ContextAssembler
from app.services.hybrid_rag import HybridRAGService
from app.services.intent_classifier import IntentClassifierService, UserIntent
from app.services.response_policies import get_response_policy
from app.services.function_calling import FunctionCallingService
from app.services.response_safety import ResponseSafetyChecker
from app.services.model_router import ModelRouter
from app.services.eval_service import EvalService
from app.services.llm_governance import LlmGovernanceService
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from app.repositories.user_memory_repo import UserMemoryRepository
from app.models.user_memory import SessionSummary, UserPreferences
from app.core.state import pause_scheduler, resume_scheduler
from app.services.gemini_handler import GeminiHandler
from app.services.semantic_cache import SemanticCache
from app.services.deterministic_responder import DeterministicResponder
from app.utils.performance_monitor import PerformanceMonitor
from app.services.compliance_guard import ComplianceGuardService

from .utils import ChatAgentUtilsMixin
from .guards import ChatAgentGuardsMixin
from .tools import ChatAgentToolsMixin
from .context import ChatAgentContextMixin
from .fallback import ChatAgentFallbackMixin
from .inference import ChatAgentInferenceMixin
from .state_manager import ChatAgentStateManagerMixin


logger = structlog.get_logger(__name__)


class ChatAgentService(
    ChatAgentUtilsMixin,
    ChatAgentGuardsMixin,
    ChatAgentToolsMixin,
    ChatAgentContextMixin,
    ChatAgentFallbackMixin,
    ChatAgentInferenceMixin,
    ChatAgentStateManagerMixin,
):
    """
    Chat Agent Service — Hybrid Architecture with Gemini.
    1. Attempts to use Google Gemini API for "smart" responses.
    2. If Gemini is unavailable or fails, falls back to local keyword parsing.
    3. This ensures 100% uptime for the user while offering LLM capabilities when available.
    """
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
        self.gemini_api_key = settings.gemini_api_key
        self.gemini_model = settings.gemini_model
        self.gemini_enabled = settings.gemini_enabled
        self.default_tenant_id = settings.llm_default_tenant_id
        self.default_workspace_id = settings.llm_default_workspace_id
        self._active_user_id = "anonymous"
        self.embedding_service = EmbeddingService()
        self.user_memory = UserMemoryRepository(db)
        self.intent_classifier = IntentClassifierService(
            self.gemini_api_key,
            self.gemini_model,
            enabled=self.gemini_enabled,
        )
        self.function_calling = FunctionCallingService()
        self.safety_checker = ResponseSafetyChecker()
        self.model_router = ModelRouter()
        self.eval_service = EvalService()
        self.llm_governance = LlmGovernanceService(db)
        self.compliance_guard = ComplianceGuardService()
        self.chat_tool_allowlist_strict = settings.chat_tool_allowlist_strict
        self.vector_store = None
        self.hybrid_rag_service = None
        self.context_assembler = ContextAssembler()
        
        self.gemini_handler = GeminiHandler(self.gemini_api_key, self.gemini_model)
        self.semantic_cache = SemanticCache(self.embedding_service)
        self.deterministic = DeterministicResponder()
        
        try:
            self.vector_store = VectorStoreService()
            self.hybrid_rag_service = HybridRAGService(self.vector_store, self.embedding_service, db)
        except Exception as exc:
            logger.warning("RAG services init failed: %s", exc)

    async def close(self) -> None:
        try:
            await self.gemini_handler.close()
        except Exception as _exc:
            logger.debug("Silenced exception", exc_info=True)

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

        # ── Parallel pre-processing to reduce latency ──
        load_history = history is None
        gather_tasks = [
            self.user_memory.get_user_profile(user_id),
            self.user_memory.get_cross_session_summary(user_id),
            self.intent_classifier.classify(message, history or []),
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
                "gemini_enabled": self.gemini_enabled,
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

        # 1. Try Gemini (Primary)
        if self.gemini_enabled:
            try:
                logger.debug(
                    "gemini_processing_start",
                    extra={"user_id": user_id, "session_id": session_id},
                )
                result = await self._process_with_gemini(
                    message,
                    history,
                    user_id,
                    intent=intent,
                    intent_params=intent_params,
                    user_profile=user_profile,
                    cross_session=cross_session,
                    response_policy=response_policy,
                )
            except Exception as e:
                if not getattr(self.gemini_handler, "is_connectivity_error", lambda x: False)(e):
                    logger.error(
                        "gemini_processing_non_connectivity_error",
                        extra={"user_id": user_id, "session_id": session_id, "error": str(e)},
                        exc_info=True,
                    )
                    if user_profile.use_strict_mode:
                        raise RuntimeError(f"Gemini failed in strict mode: {e}") from e
                    notice = (
                        " AI processing error. "
                        "Using local fallback responses."
                    )
                    result = await self._process_locally(message, user_id, notice, intent=intent)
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
                    raise RuntimeError(f"Gemini failed in strict mode: {e}") from e
                logger.warning("Gemini failed/unavailable (%s). Falling back to local.", e)
                logger.debug(
                    "gemini_processing_exception",
                    extra={
                        "user_id": user_id,
                        "session_id": session_id,
                        "error": str(e),
                    },
                )
                notice = (
                    " Gemini API unavailable. "
                    "Using local fallback responses."
                )
                result = await self._process_locally(message, user_id, notice, intent=intent)
        else:
            if user_profile.use_strict_mode:
                raise RuntimeError(
                    f"Gemini disabled while strict mode is enabled for user={user_id}. "
                    "Enable Gemini or disable strict mode."
                )
            logger.debug(
                "local_fallback_selected",
                extra={"user_id": user_id, "session_id": session_id},
            )
            notice = (
                " Gemini API disabled. "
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
        await self._save_message(user_id, session_id, user_msg_doc)
        await asyncio.gather(
            self._auto_title_if_needed(user_id, session_id, message),
            self._save_message(user_id, session_id, assistant_msg_doc),
        )
        result["session_id"] = session_id
        result["intent"] = intent.value
        result["intent_class"] = intent_bucket
        result["policy"] = response_policy

        asyncio.create_task(self._maybe_create_summary(user_id, session_id))
        return result

    async def process_message_stream(
        self,
        message: str,
        history: List[Dict[str, str]] | None = None,
        user_id: str = "default",
        session_id: str | None = None,
    ):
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

        load_history = history is None
        gather_tasks = [
            self.user_memory.get_user_profile(user_id),
            self.user_memory.get_cross_session_summary(user_id),
            self.intent_classifier.classify(message, history or []),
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

        if self.deterministic.can_handle(intent, message):
            logger.info("deterministic_stream_fast_path", extra={"intent": intent.value})
            if intent == UserIntent.SMALL_TALK:
                result = self.deterministic.format_greeting(message)
            else:
                tool_name, tool_args = self.deterministic.resolve_tool(intent, message)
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

        context, sources, source_details = await self._build_context_with_memory(
            message=message, history=history, intent=intent, intent_params=intent_params,
            user_profile=user_profile, cross_session=cross_session, response_policy=response_policy,
        )
        allowed_tools = self._allowed_tools_for_intent(intent)
        selected_model = await self.model_router.route(intent, user_profile)
        system_prompt = (
            f"{self.IMPROVED_SYSTEM if hasattr(self, 'IMPROVED_SYSTEM') else ''}\n"
            f"ALLOWED_TOOLS: {', '.join(allowed_tools) if allowed_tools else 'none'}\n"
            "If calling a tool, output TOOL:{{\"tool\":\"name\",\"args\":{{}}}} on line 1."
        )

        full_response = ""
        first_line_checked = False
        tool_name = "none"
        tool_args = {}
        tool_output = None

        if self.gemini_enabled:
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
            engine_used = "gemini"
            try:
                async for token in self.gemini_handler.stream(system_prompt, context, model=selected_model):
                    full_response += token
                    if not first_line_checked:
                        if "\n" in full_response:
                            first_line = full_response.split("\n", 1)[0].strip()
                            first_line_checked = True
                            if first_line.startswith("TOOL:"):
                                try:
                                    if self.chat_tool_allowlist_strict:
                                        tool_name, tool_args = await self.function_calling.parse_validate_allowlisted(
                                            first_line,
                                            allowed_tools=allowed_tools,
                                        )
                                    else:
                                        tool_name, tool_args = await self.function_calling.parse_and_validate(first_line)
                                    full_response = full_response.split("\n", 1)[1] if "\n" in full_response else ""
                                except Exception:
                                    tool_name = "none"
                            elif first_line.startswith("{"):
                                parsed = self._try_parse_tool_json_line(first_line)
                                if parsed:
                                    try:
                                        if self.chat_tool_allowlist_strict:
                                            tool_name, tool_args = await self.function_calling.parse_validate_allowlisted(
                                                first_line,
                                                allowed_tools=allowed_tools,
                                            )
                                        else:
                                            tool_name, tool_args = await self.function_calling.parse_and_validate(first_line)
                                        full_response = full_response.split("\n", 1)[1] if "\n" in full_response else ""
                                    except Exception as _exc:
                                        logger.debug("Silenced exception", exc_info=True)
                            if tool_name == "none":
                                yield {"type": "token", "content": full_response}
                        continue
                    else:
                        yield {"type": "token", "content": token}
            except Exception as exc:
                stream_error = type(exc).__name__
                error_msg = str(exc).lower()
                # Check for rate limit (429) or resource exhausted errors
                if "429" in error_msg or "resource exhausted" in error_msg or "rate limit" in error_msg:
                    logger.warning("Gemini rate limit (429). Falling back to local processing.")
                    engine_used = "fallback"
                    notice = "⚡ Gemini API rate limited. Using local fallback responses."
                    result = await self._process_locally(message, user_id, notice, intent=intent)
                    full_response = result.get("response", "")
                    sources = result.get("sources", ["local_fallback"])
                    source_details = result.get("source_details", [{"type": "fallback", "content": "Rate limit fallback"}])
                    tool_name = result.get("tool", "none")
                    yield {"type": "token", "content": full_response}
                    # Continue with normal flow (sources, done)
                else:
                    yield {"type": "error", "message": f"Gemini error: {str(exc)[:200]}"}
                    return
            finally:
                PerformanceMonitor.log_phase(
                    "gemini_inference_stream",
                    stream_timer,
                    result=full_response,
                    model=selected_model,
                    error=stream_error,
                )
        else:
            engine_used = "fallback"
            result = await self._process_locally(message, user_id, intent=intent)
            yield {"type": "token", "content": result.get("response", "")}
            full_response = result.get("response", "")
            sources = result.get("sources", ["local_fallback"])
            source_details = result.get("source_details", [{"type": "fallback", "content": "Gemini disabled"}])
            tool_name = result.get("tool", "none")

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

        now = datetime.now(timezone.utc).isoformat()
        await self._save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
        await asyncio.gather(
            self._auto_title_if_needed(user_id, session_id, message),
            self._save_message(user_id, session_id, {
                "id": str(uuid4()), "role": "assistant", "content": full_response,
                "tool": tool_name, "engine": engine_used, "sources": sources, "timestamp": now,
            }),
        )
        asyncio.create_task(self._maybe_create_summary(user_id, session_id))
        yield {"type": "done", "session_id": session_id, "response": full_response}
        
        if tool_name == "none" and not full_response.startswith(""):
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

import asyncio
import logging
from typing import AsyncGenerator, Dict, Any, List
from uuid import uuid4

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.repositories.user_memory_repo import UserMemoryRepository
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from app.services.intent_classifier import IntentClassifierService
from app.services.response_policies import get_response_policy
from app.services.response_safety import ResponseSafetyChecker
from app.services.gemini_handler import GeminiHandler
from app.services.semantic_cache import SemanticCache
from app.services.function_calling import FunctionCallingService
from app.services.model_router import ModelRouter
from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService
from app.services.rag_context_assembler import ContextAssembler
from app.services.hybrid_rag import HybridRAGService
from app.utils.performance_monitor import PerformanceMonitor

# Sub-modules
from app.services.agent.session_manager import SessionManager
from app.services.agent.tool_executor import ToolExecutor
from app.services.agent.context_builder import ContextBuilder
from app.services.agent.response_generator import ResponseGenerator

logger = logging.getLogger(__name__)

class ChatOrchestrator:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.gemini_api_key = settings.gemini_api_key
        self.gemini_model = settings.gemini_model
        self.gemini_enabled = settings.gemini_enabled

        self.user_memory = UserMemoryRepository(db)
        self.market_repo = MarketDataRepository(db)
        self.risk_repo = RiskSignalsRepository(db)

        self.intent_classifier = IntentClassifierService(
            self.gemini_api_key,
            self.gemini_model,
            enabled=self.gemini_enabled,
        )
        self.safety_checker = ResponseSafetyChecker()
        self.embedding_service = EmbeddingService()
        self.function_calling = FunctionCallingService()
        self.model_router = ModelRouter()
        
        self.gemini_handler = GeminiHandler(self.gemini_api_key, self.gemini_model)
        self.semantic_cache = SemanticCache(self.embedding_service)
        self.context_assembler = ContextAssembler()

        try:
            self.vector_store = VectorStoreService()
            self.hybrid_rag_service = HybridRAGService(self.vector_store, self.embedding_service, db)
        except Exception as exc:
            self.hybrid_rag_service = None
            logger.warning("RAG services init failed: %s", exc)

        # Agent sub-components
        self.session_manager = SessionManager(db)
        self.tool_executor = ToolExecutor(db)
        self.context_builder = ContextBuilder(
            self.hybrid_rag_service,
            self.context_assembler,
            self.market_repo,
            prediction_orch=self.tool_executor.prediction_orch,
            risk_repo=self.risk_repo,
            tool_executor=self.tool_executor,
        )
        self.response_generator = ResponseGenerator(
            self.gemini_handler,
            self.function_calling,
            self.semantic_cache,
            self.model_router,
            self.tool_executor,
            self.session_manager,
        )

    async def close(self) -> None:
        try:
            await self.ollama_handler.close()
        except Exception:
            pass

    @PerformanceMonitor.measure_phase("total")
    async def process_message_stream(
        self,
        message: str,
        history: List[Dict[str, str]] | None = None,
        user_id: str = "default",
        session_id: str | None = None,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        
        if session_id is None:
            session_id = str(uuid4())

        from app.tasks.scheduler import pause_scheduler, resume_scheduler
        pause_scheduler()
        try:
            history = history or []
            is_safe, reason = self.safety_checker.check_prompt(message, history)
            if not is_safe:
                logger.warning(f"Prompt rejected: {reason}")
                yield {"type": "error", "message": f"Message rejected: {reason}"}
                return

            intent, intent_params = await self.intent_classifier.classify(message, history)
            await self.session_manager.save_intent_to_session(user_id, session_id, intent.value)
            
            user_profile = await self.user_memory.get_or_create_profile(user_id)
            cross_session = await self.user_memory.get_relevant_cross_session_context(user_id, message)
            response_policy = get_response_policy(intent, user_profile)

            context, sources, source_details = await self.context_builder.build_context_with_memory(
                message, history, intent, intent_params, user_profile, cross_session, response_policy
            )

            # Delegate to ResponseGenerator
            async for chunk in self.response_generator.generate_response_stream(
                message=message,
                user_id=user_id,
                session_id=session_id,
                intent=intent,
                context=context,
                sources=sources,
                source_details=source_details,
                user_profile=user_profile,
            ):
                yield chunk

        except Exception as e:
            logger.error(f"Stream error: {e}", exc_info=True)
            yield {"type": "error", "message": "An internal error occurred during streaming."}
        finally:
            resume_scheduler()

    @PerformanceMonitor.measure_phase("total")
    async def process_message(
        self,
        message: str,
        history: List[Dict[str, str]] | None = None,
        user_id: str = "default",
        session_id: str | None = None,
    ) -> Dict[str, Any]:
        result = {"response": "", "session_id": session_id, "sources": []}
        async for chunk in self.process_message_stream(message, history, user_id, session_id):
            if chunk.get("type") == "done":
                result["response"] = chunk.get("response", "")
                result["session_id"] = chunk.get("session_id", session_id)
            elif chunk.get("type") == "sources":
                result["sources"] = chunk.get("sources", [])
            elif chunk.get("type") == "tool_result":
                result["tool"] = chunk.get("tool")
                result["tool_output"] = chunk.get("output")
        return result

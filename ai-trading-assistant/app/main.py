"""
FastAPI application factory.
Wires up lifecycle hooks, middleware, exception handlers, and routers.
"""
import logging
import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.config import settings
from app.core.database import connect_to_mongo, close_mongo_connection, get_database, is_connected
from app.core.redis import connect_to_redis, close_redis_connection, get_redis as get_redis_client
from app.core.exceptions import AppException
from app.core.logging_config import configure_logging
from app.core.tracing import initialize_tracing
from app.dependencies import limiter
from app.middleware.auth import AuthTokenMiddleware
from app.tasks.scheduler import start_scheduler, stop_scheduler
from app.services.vector_store import VectorStoreService
from app.services.service_container import service_container
from app.services.rag_ingestion import RAGIngestionService
from app.services.embedding import EmbeddingService
from app.services.websocket_manager import get_ws_manager
from app.services.realtime_orchestrator import get_realtime_orchestrator
from app.routers import (
    data_collector,
    feature_engineering,
    ml_engine,
    decisions,
    risk_management,
    backtesting,
    explanation,
    monitoring,
    portfolio,
    streaming,
    chat,
    sandbox,
    strategies,
    pinecone_management,
)

configure_logging(debug=settings.api_debug)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Manage app startup and shutdown resources."""
    logger.info("Starting AI Trading Assistant API")
        # Initialize distributed tracing (OpenTelemetry)
        try:
            initialize_tracing()
            logger.info("✅ Distributed tracing initialized")
        except Exception as exc:
            logger.warning("OpenTelemetry initialization failed (non-fatal): %s", exc)
    
    
    # P0.5: Production security validation
    # Enforce authentication in production to prevent user impersonation
    if settings.environment == "production" and not settings.auth_enabled:
        logger.critical(
            "❌ SECURITY VIOLATION: Production environment requires auth_enabled=true. "
            "Refusing to start. Set ENVIRONMENT=local or ENVIRONMENT=development to disable auth."
        )
        raise RuntimeError(
            "Production environment requires ENVIRONMENT=production with auth_enabled=true. "
            "x-user-id trust is forbidden in production."
        )
    
    # Warn if debug mode is enabled in production (potential security issue)
    if settings.environment == "production" and settings.api_debug:
        logger.warning(
            "⚠️  SECURITY WARNING: api_debug=true in production environment. "
            "This allows verbose error messages and development features. Consider disabling."
        )
    
    await connect_to_mongo()
    await connect_to_redis()

    db = get_database()
    application.state.db = db
    application.state.redis = get_redis_client()
    application.state.service_container = service_container
    if db is not None:
        try:
            await db.chat_sessions.create_index(
                [("user_id", 1), ("session_id", 1)],
                unique=True,
                name="user_session_compound",
            )
            logger.info("chat_sessions compound index ensured on (user_id, session_id)")
        except Exception as exc:
            logger.warning("Failed to ensure chat_sessions index: %s", exc)
        try:
            await db.chat_history.create_index(
                [("user_id", 1), ("session_id", 1), ("timestamp", -1)],
                name="chat_history_user_session_ts",
            )
            await db.chat_history.create_index(
                [("user_id", 1), ("timestamp", -1)],
                name="chat_history_user_ts",
            )
            await db.chat_history.create_index(
                [("user_id", 1), ("session_id", 1), ("id", 1)],
                unique=True,
                sparse=True,
                name="chat_history_user_session_message_id",
            )
            logger.info("chat_history indexes ensured")
        except Exception as exc:
            logger.warning("Failed to ensure chat_history indexes: %s", exc)
        try:
            await db.decision_history.create_index(
                [("user_id", 1), ("created_at", -1)],
                name="decision_history_user_created_at",
            )
            await db.decision_history.create_index(
                [("user_id", 1), ("_id", -1)],
                name="decision_history_user_id_pagination",
            )
            await db.decision_history.create_index(
                [
                    ("user_id", 1),
                    ("recommendation.symbol", 1),
                    ("recommendation.timeframe", 1),
                    ("created_at", -1),
                ],
                name="decision_history_user_symbol_timeframe_created_at",
            )
            await db.decision_history.create_index(
                [
                    ("user_id", 1),
                    ("recommendation.confidence", -1),
                    ("recommendation.action", 1),
                    ("created_at", -1),
                ],
                name="decision_history_user_confidence_action_created_at",
            )
            await db.decision_history.create_index(
                [("user_id", 1), ("recommendation.signal_id", 1)],
                unique=True,
                sparse=True,
                name="decision_history_user_signal_id",
            )
            if settings.decision_history_ttl_days > 0:
                await db.decision_history.create_index(
                    [("created_at", 1)],
                    expireAfterSeconds=int(settings.decision_history_ttl_days) * 24 * 60 * 60,
                    name="decision_history_ttl_created_at",
                )
            logger.info("decision_history indexes ensured")
        except Exception as exc:
            logger.warning("Failed to ensure decision_history indexes: %s", exc)
    if db is not None:
        await service_container.initialize(db)
        logger.info("Service container initialized")
    else:
        logger.warning("Service container skipped: no MongoDB connection")

    try:
        vector_store = VectorStoreService()
        await vector_store.bootstrap_default_collections()
        application.state.vector_store = vector_store
        logger.info("Vector store initialized")
    except Exception as exc:
        application.state.vector_store = None
        logger.warning("Vector store initialization failed: %s", exc)

    # Initial RAG ingestion at startup so vector store isn't empty
    # Run in background to prevent blocking API startup (which causes 5-minute Network Errors on frontend)
    if db is not None and application.state.vector_store is not None:
        async def run_rag_ingestion():
            try:
                ingestion = RAGIngestionService(
                    db=db,
                    vector_store=application.state.vector_store,
                    embedding_service=EmbeddingService(),
                )
                summary = await ingestion.ingest_all(limit_per_collection=500)
                logger.info("Startup RAG ingestion completed", extra=summary)
            except Exception as exc:
                logger.warning("Startup RAG ingestion failed (non-fatal): %s", exc)
        
        asyncio.create_task(run_rag_ingestion())

    if is_connected():
        start_scheduler()
    else:
        logger.warning("Scheduler skipped: no MongoDB connection")

    try:
        ws_manager = await get_ws_manager()
        application.state.ws_manager = ws_manager
        logger.info("WebSocket manager initialized")

        if db is not None:
            realtime_orch = await get_realtime_orchestrator(db)
            application.state.realtime_orchestrator = realtime_orch
            logger.info("RealTimeOrchestrator initialized")
        else:
            logger.warning("RealTimeOrchestrator skipped: no MongoDB connection")
    except Exception as exc:
        logger.error("Error initializing real-time services: %s", exc)

    yield

    try:
        ws_manager = getattr(application.state, "ws_manager", None)
        if ws_manager:
            await ws_manager.close()
            logger.info("WebSocket manager closed")

        realtime_orch = getattr(application.state, "realtime_orchestrator", None)
        if realtime_orch:
            await realtime_orch.shutdown()
            logger.info("RealTimeOrchestrator shut down")
    except Exception as exc:
        logger.error("Error shutting down real-time services: %s", exc)

    stop_scheduler()
    await service_container.close_all()
    await close_redis_connection()
    await close_mongo_connection()
    logger.info("AI Trading Assistant API shut down")


app = FastAPI(
    title="AI Trading Assistant",
    description="Hedera-based AI trading assistant - FastAPI + MongoDB backend",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)

configured_origins = [
    origin.strip()
    for origin in settings.cors_allowed_origins.split(",")
    if origin.strip()
]
if not configured_origins:
    configured_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]

app.add_middleware(
    CORSMiddleware,
    allow_origins=configured_origins,
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)
app.add_middleware(AuthTokenMiddleware)


@app.exception_handler(AppException)
async def app_exception_handler(_request: Request, exc: AppException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.message})


app.include_router(data_collector.router)
app.include_router(feature_engineering.router)
app.include_router(ml_engine.router)
app.include_router(decisions.router)
app.include_router(risk_management.router)
app.include_router(backtesting.router)
app.include_router(explanation.router)
app.include_router(monitoring.router)
app.include_router(portfolio.router)
app.include_router(streaming.router)
app.include_router(chat.router)
app.include_router(sandbox.router)
app.include_router(strategies.router)
app.include_router(pinecone_management.router)


@app.get("/", tags=["Root"])
async def root():
    return {
        "service": "AI Trading Assistant",
        "version": "0.1.0",
        "docs": "/docs",
        "mongodb": "connected" if is_connected() else "disconnected",
    }

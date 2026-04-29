"""
FastAPI application factory.
Wires up lifecycle hooks, middleware, exception handlers, and routers.
"""
import asyncio
import structlog
from contextlib import asynccontextmanager
from urllib.parse import urlsplit, urlunsplit

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from slowapi import _rate_limit_exceeded_handler
from slowapi.errors import RateLimitExceeded

from app.config import settings
from app.core.database import connect_to_mongo, close_mongo_connection, get_database, is_connected
from app.core.redis import connect_to_redis, close_redis_connection, get_redis as get_redis_client
from app.core.exceptions import AppException
from app.core.error_envelope import normalize_http_detail
from app.core.logging_config import configure_logging
from app.dependencies import limiter
from app.middleware.auth import AuthTokenMiddleware
from app.middleware.correlation import CorrelationIdMiddleware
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
    risk_management,
    backtesting,
    explanation,
    monitoring,
    portfolio,
    streaming,
    chat,
    sandbox,
    strategies,
    decisions,
    social_trading,
)

configure_logging(debug=settings.api_debug)
logger = structlog.get_logger(__name__)


@asynccontextmanager
async def lifespan(application: FastAPI):
    """Manage app startup and shutdown resources."""
    logger.info("Starting AI Trading Assistant API")
    await connect_to_mongo()
    await connect_to_redis()

    db = get_database()
    application.state.db = db
    application.state.redis = get_redis_client()
    application.state.service_container = service_container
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
        
        task = asyncio.create_task(run_rag_ingestion())
        task.add_done_callback(
            lambda t: logger.error("RAG task crashed: %s", t.exception()) 
            if not t.cancelled() and t.exception() else None
        )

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

def _normalize_origin(origin: str) -> str:
    raw = (origin or "").strip().strip("'\"").rstrip("/")
    if not raw:
        return ""
    try:
        parsed = urlsplit(raw)
        if parsed.scheme and parsed.netloc:
            # Normalize host casing and remove trailing slash variance.
            return urlunsplit((parsed.scheme.lower(), parsed.netloc.lower(), "", "", ""))
    except Exception:
        pass
    return raw


configured_origins = [
    normalized
    for normalized in (
        _normalize_origin(origin)
        for origin in settings.cors_allowed_origins.split(",")
    )
    if normalized
]
if not configured_origins:
    configured_origins = ["http://localhost:3000", "http://127.0.0.1:3000"]

# Always keep local dev origins available in non-production unless explicitly removed.
if settings.environment.lower() != "production":
    dev_defaults = {"http://localhost:3000", "http://127.0.0.1:3000"}
    configured_origins = sorted(set(configured_origins).union(dev_defaults))

configured_methods = [
    method.strip().upper()
    for method in settings.cors_allowed_methods.split(",")
    if method.strip()
]
if not configured_methods:
    configured_methods = ["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"]

configured_headers = [
    header.strip()
    for header in settings.cors_allowed_headers.split(",")
    if header.strip()
]
if not configured_headers:
    configured_headers = ["Authorization", "Content-Type", "X-Auth-Token", "X-User-Id"]

# Ensure internal observability headers used by the web client are always accepted.
required_cors_headers = ["X-Correlation-Id"]
configured_headers_lower = {header.lower() for header in configured_headers}
for required_header in required_cors_headers:
    if required_header.lower() not in configured_headers_lower:
        configured_headers.append(required_header)
        configured_headers_lower.add(required_header.lower())

app.add_middleware(AuthTokenMiddleware)
app.add_middleware(CorrelationIdMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=configured_origins,
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$" if settings.environment.lower() != "production" else None,
    allow_credentials=True,
    allow_methods=configured_methods,
    allow_headers=configured_headers,
)


@app.exception_handler(AppException)
async def app_exception_handler(_request: Request, exc: AppException):
    return JSONResponse(status_code=exc.status_code, content={"error": exc.message})


@app.exception_handler(HTTPException)
async def http_exception_handler(_request: Request, exc: HTTPException):
    detail = normalize_http_detail(exc.detail, fallback_code=f"HTTP_{exc.status_code}")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "status": "error",
            "error": detail,
        },
    )


from fastapi import APIRouter

api_v1 = APIRouter(prefix="/api/v1")
api_v1.include_router(data_collector.router)
api_v1.include_router(feature_engineering.router)
api_v1.include_router(ml_engine.router)
api_v1.include_router(risk_management.router)
api_v1.include_router(backtesting.router)
api_v1.include_router(explanation.router)
api_v1.include_router(monitoring.router)
api_v1.include_router(portfolio.router)
api_v1.include_router(streaming.router)
api_v1.include_router(chat.router)
api_v1.include_router(sandbox.router)
api_v1.include_router(strategies.router)
api_v1.include_router(decisions.router)
api_v1.include_router(social_trading.router)

app.include_router(api_v1)


@app.get("/", include_in_schema=False)
async def root():
    return {
        "service": "AI Trading Assistant",
        "version": "0.1.0",
        "docs": "/docs",
    }

@app.get("/health", tags=["System"])
async def health_check():
    """Liveness probe for k8s/Docker."""
    return {"status": "ok", "service": "AI Trading Assistant"}

@app.get("/readyz", tags=["System"])
async def readiness_probe(request: Request):
    """Readiness probe checking backing services."""
    db_ok = is_connected()
    redis_ok = getattr(request.app.state, "redis", None) is not None
    vs_ok = getattr(request.app.state, "vector_store", None) is not None
    
    is_ready = db_ok
    status_code = 200 if is_ready else 503
    
    return JSONResponse(
        status_code=status_code,
        content={
            "ready": is_ready,
            "dependencies": {
                "mongodb": "connected" if db_ok else "disconnected",
                "redis": "connected" if redis_ok else "disconnected",
                "vector_store": "initialized" if vs_ok else "unavailable"
            }
        }
    )

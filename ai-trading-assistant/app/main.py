"""
FastAPI application factory.
Wires up lifecycle hooks, middleware, exception handlers, and routers.
"""
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.config import settings
from app.core.database import connect_to_mongo, close_mongo_connection, get_database, is_connected
from app.core.redis import connect_to_redis, close_redis_connection
from app.core.exceptions import AppException
from app.tasks.scheduler import start_scheduler, stop_scheduler
from app.services.websocket_manager import get_ws_manager
from app.services.realtime_orchestrator import get_realtime_orchestrator

# ── Routers ──────────────────────────────────────────────────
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
)

logger = logging.getLogger(__name__)

# ── Configure logging ────────────────────────────────────────
logging.basicConfig(
    level=logging.DEBUG if settings.api_debug else logging.INFO,
    format="%(asctime)s │ %(levelname)-8s │ %(name)s │ %(message)s",
)


# ── Lifespan (startup / shutdown) ────────────────────────────
@asynccontextmanager
async def lifespan(application: FastAPI):
    """Manage app startup and shutdown resources."""
    # Startup
    logger.info("🚀 Starting AI Trading Assistant API …")
    await connect_to_mongo()
    await connect_to_redis()

    # Store DB in app state for dependency injection (may be None)
    db = get_database()
    application.state.db = db

    # Start background scheduler only if DB is available
    if is_connected():
        start_scheduler()
    else:
        logger.warning("⚠️  Scheduler skipped — no MongoDB connection.")

    # Initialize WebSocket manager and RealTimeOrchestrator
    try:
        ws_manager = await get_ws_manager()
        application.state.ws_manager = ws_manager
        logger.info("✅ WebSocket manager initialized")
        
        if db is not None:
            realtime_orch = await get_realtime_orchestrator(db)
            application.state.realtime_orchestrator = realtime_orch
            logger.info("✅ RealTimeOrchestrator initialized")
        else:
            logger.warning("⚠️  RealTimeOrchestrator skipped — no MongoDB connection.")
    except Exception as e:
        logger.error(f"❌ Error initializing real-time services: {e}")

    yield  # ← app is running

    # Shutdown
    try:
        # Graceful shutdown of WebSocket manager and RealTimeOrchestrator
        ws_manager = getattr(application.state, 'ws_manager', None)
        if ws_manager:
            await ws_manager.close()
            logger.info("✅ WebSocket manager closed")
        
        realtime_orch = getattr(application.state, 'realtime_orchestrator', None)
        if realtime_orch:
            await realtime_orch.shutdown()
            logger.info("✅ RealTimeOrchestrator shut down")
    except Exception as e:
        logger.error(f"⚠️  Error shutting down real-time services: {e}")

    stop_scheduler()
    await close_redis_connection()
    await close_mongo_connection()
    logger.info("👋 AI Trading Assistant API shut down.")


# ── App factory ──────────────────────────────────────────────
app = FastAPI(
    title="AI Trading Assistant",
    description="Hedera-based AI trading assistant — FastAPI + MongoDB backend",
    version="0.1.0",
    lifespan=lifespan,
    docs_url="/docs",
    redoc_url="/redoc",
)

# ── CORS ─────────────────────────────────────────────────────
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # tighten in production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ── Exception handlers ───────────────────────────────────────
@app.exception_handler(AppException)
async def app_exception_handler(_request: Request, exc: AppException):
    return JSONResponse(
        status_code=exc.status_code,
        content={"error": exc.message},
    )


# ── Register routers ────────────────────────────────────────
app.include_router(data_collector.router)
app.include_router(feature_engineering.router)
app.include_router(ml_engine.router)
app.include_router(risk_management.router)
app.include_router(backtesting.router)
app.include_router(explanation.router)
app.include_router(monitoring.router)
app.include_router(portfolio.router)
app.include_router(streaming.router)
app.include_router(chat.router)


# ── Root route ───────────────────────────────────────────────
@app.get("/", tags=["Root"])
async def root():
    return {
        "service": "AI Trading Assistant",
        "version": "0.1.0",
        "docs": "/docs",
        "mongodb": "connected" if is_connected() else "disconnected",
    }

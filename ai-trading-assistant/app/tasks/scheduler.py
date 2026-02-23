"""
Background task scheduler.
Uses APScheduler to run periodic full pipeline:
data collection -> feature engineering -> prediction -> explanation -> risk -> alerts.
"""
from datetime import datetime, timezone

import asyncio

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import settings
from app.core.database import get_database
from app.services.data_collector import DataCollectorService
from app.services.feature_engineering import FeatureEngineeringService
from app.services.orchestrators import (
    PredictionOrchestrator,
    ExplanationOrchestrator,
    RiskOrchestrator,
    AlertOrchestrator,
)
from app.services.orchestrators_portfolio import PortfolioOrchestrator
from app.services.rag_ingestion import RAGIngestionService
from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService

logger = structlog.get_logger(__name__)

scheduler = AsyncIOScheduler()
_scheduler_vector_store: VectorStoreService | None = None
_scheduler_embedding_service: EmbeddingService | None = None

# ── Chat priority gate ───────────────────────────────────────
# When chat is active, the scheduler defers heavy work.
_chat_idle = asyncio.Event()
_chat_idle.set()  # idle by default (scheduler may run)


def pause_scheduler() -> None:
    """Signal that a chat request is being processed — scheduler should wait."""
    _chat_idle.clear()


def resume_scheduler() -> None:
    """Signal that chat processing finished — scheduler may proceed."""
    _chat_idle.set()


def _get_scheduler_rag_dependencies() -> tuple[VectorStoreService, EmbeddingService]:
    """Reuse heavy RAG dependencies across scheduler runs."""
    global _scheduler_vector_store, _scheduler_embedding_service
    if _scheduler_vector_store is None:
        _scheduler_vector_store = VectorStoreService()
    if _scheduler_embedding_service is None:
        _scheduler_embedding_service = EmbeddingService()
    return _scheduler_vector_store, _scheduler_embedding_service


async def _collect_compute_predict_explain_risk_alert():
    """Run full periodic pipeline."""
    # Defer if a chat request is being processed (avoid CPU contention).
    if not _chat_idle.is_set():
        try:
            await asyncio.wait_for(_chat_idle.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            logger.info("scheduler_deferred_chat_active")
            return

    try:
        db = get_database()

        collector = DataCollectorService(db)
        feature_eng = FeatureEngineeringService(db)
        pred_orch = PredictionOrchestrator(db)
        explain_orch = ExplanationOrchestrator(db)
        risk_orch = RiskOrchestrator(db)
        alert_orch = AlertOrchestrator(db)
        portfolio_orch = PortfolioOrchestrator(db)

        symbols = ["HBAR/USDT"]

        logger.info("portfolio_update_started", phase=2)
        portfolio_state = await portfolio_orch.update_portfolio_state()
        portfolio_value = portfolio_state.get("portfolio_value", 10000.0)
        logger.info("portfolio_updated", portfolio_value=portfolio_value)

        for symbol in symbols:
            logger.info("pipeline_started", symbol=symbol)

            logger.info("pipeline_step", step=1, action="collect_data", symbol=symbol)
            await collector.collect_all(symbol)

            logger.info("pipeline_step", step=2, action="compute_features", symbol=symbol)
            await feature_eng.compute_features(symbol, "1h")

            logger.info("pipeline_step", step=3, action="run_inference", symbol=symbol, model_type="ensemble")
            await pred_orch.predict(symbol, "1h", model_type="ensemble")

            logger.info("pipeline_step", step=4, action="generate_explanations", symbol=symbol, use_shap=True)
            await explain_orch.explain(symbol, "1h", use_shap=True, use_llm=False)

            logger.info("pipeline_step", step=5, action="evaluate_risk", symbol=symbol)
            current_position = await portfolio_orch.get_position_allocation(symbol)
            current_exposure_pct = current_position.get("pct_of_portfolio", 0.0) * 100

            await risk_orch.evaluate(
                symbol=symbol,
                timeframe="1h",
                portfolio_value=portfolio_value,
                current_exposure_pct=current_exposure_pct,
                peak_portfolio_value=portfolio_value,
                current_portfolio_value=portfolio_value,
                risk_per_trade_pct=2.0,
                max_exposure_pct=25.0,
                max_drawdown_pct=10.0,
            )

            logger.info("pipeline_step", step=6, action="check_alerts", symbol=symbol)
            await alert_orch.check_and_broadcast(symbol, "1h")

            if settings.scheduler_rag_ingestion_enabled:
                logger.info("pipeline_step", step=7, action="rag_ingestion", symbol=symbol)
                vector_store, embedding_service = _get_scheduler_rag_dependencies()
                ingestion_service = RAGIngestionService(
                    db=db,
                    vector_store=vector_store,
                    embedding_service=embedding_service,
                )
                ingestion_summary = await ingestion_service.ingest_all(limit_per_collection=1000)
                logger.info("RAG ingestion completed", **ingestion_summary)
            else:
                logger.info(
                    "pipeline_step_skipped",
                    step=7,
                    action="rag_ingestion",
                    symbol=symbol,
                    reason="scheduler_rag_ingestion_enabled=false",
                )

            logger.info("pipeline_completed", symbol=symbol)

    except Exception as exc:
        logger.error("scheduled_job_failed", error=str(exc), exc_info=True)


def start_scheduler():
    """Register jobs and start the scheduler."""
    if not settings.scheduler_enabled:
        logger.info("scheduler_disabled")
        return

    scheduler.add_job(
        _collect_compute_predict_explain_risk_alert,
        trigger=IntervalTrigger(minutes=settings.data_collection_interval_minutes),
        id="full_pipeline_job",
        name="Full Pipeline: Collect -> Features -> Predict -> Explain -> Risk -> Alerts",
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc),
    )
    scheduler.start()
    logger.info("scheduler_started", interval_minutes=settings.data_collection_interval_minutes)


def stop_scheduler():
    """Gracefully shut down the scheduler."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("scheduler_stopped")

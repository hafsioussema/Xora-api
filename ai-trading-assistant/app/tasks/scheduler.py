"""
Background task scheduler.
Uses APScheduler to run periodic full pipeline:
data collection -> feature engineering -> prediction -> explanation -> risk -> alerts.
"""
from datetime import datetime, timezone, timedelta

import asyncio

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from apscheduler.triggers.cron import CronTrigger

from app.config import settings
from app.core.database import get_database
from app.services.rag_ingestion import RAGIngestionService
from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService
from app.services.analytics_intelligence import AnalyticsIntelligenceService
from app.services.decision_engine import DecisionEngineService
from app.services.service_container import service_container
from app.services.ml_engine import MLEngineService
from app.services.ml.model_health import ModelHealthMonitor
from app.services.ml_governance import MLGovernanceService
from app.core.state import _chat_idle, pause_scheduler, resume_scheduler

logger = structlog.get_logger(__name__)

scheduler = AsyncIOScheduler()
_scheduler_vector_store: VectorStoreService | None = None
_scheduler_embedding_service: EmbeddingService | None = None

def _get_scheduler_rag_dependencies() -> tuple[VectorStoreService, EmbeddingService]:
    """Reuse heavy RAG dependencies across scheduler runs."""
    global _scheduler_vector_store, _scheduler_embedding_service
    if _scheduler_vector_store is None:
        _scheduler_vector_store = VectorStoreService()
    if _scheduler_embedding_service is None:
        _scheduler_embedding_service = EmbeddingService()
    return _scheduler_vector_store, _scheduler_embedding_service


async def _resolve_scheduler_risk_pct(db) -> float:
    """Resolve average risk-per-trade across active users for the global scheduler."""
    try:
        active_user_ids = await db["decision_alert_preferences"].distinct(
            "user_id", {"enabled": True}
        )
        if not active_user_ids:
            return 2.0

        cursor = db["users"].find(
            {"_id": {"$in": active_user_ids}},
            {"riskTolerance": 1},
        )
        docs = await cursor.to_list(length=len(active_user_ids))
        
        # Maps user-friendly names to percentage values
        risk_map = {
            "conservative": 1.0,
            "medium": 2.0,
            "aggressive": 3.0,
        }
        
        pcts = [
            risk_map.get(str(doc.get("riskTolerance") or "medium"), 2.0)
            for doc in docs
        ]
        return round(sum(pcts) / len(pcts), 2) if pcts else 2.0
    except Exception:
        logger.debug("scheduler_risk_pct_resolve_failed", exc_info=True)
        return 2.0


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

        # Use DI container singletons instead of creating fresh instances
        if not service_container.is_initialized():
            await service_container.initialize(db)

        collector = service_container.get_data_collector()
        feature_eng = service_container.get_feature_engineering()
        pred_orch = service_container.get_prediction_orchestrator()
        explain_orch = service_container.get_explanation_orchestrator()
        risk_orch = service_container.get_risk_orchestrator()
        alert_orch = service_container.get_alert_orchestrator()
        portfolio_orch = service_container.get_portfolio_orchestrator()
        symbols = [s.strip() for s in settings.trading_supported_symbols.split(",") if s.strip()]
        if not symbols:
            symbols = ["HBAR/USDT"]

        logger.info("portfolio_update_started", phase=2)
        portfolio_state = await portfolio_orch.update_portfolio_state()
        portfolio_value = portfolio_state.get("portfolio_value", 10000.0)
        peak_portfolio_value = portfolio_state.get("peak_portfolio_value", portfolio_value)
        logger.info("portfolio_updated", portfolio_value=portfolio_value, peak=peak_portfolio_value)

        # Resolve risk-per-trade from active users' riskTolerance profiles once for all symbols
        risk_per_trade_pct = await _resolve_scheduler_risk_pct(db)
        logger.info("risk_per_trade_resolved", risk_per_trade_pct=risk_per_trade_pct)

        semaphore = asyncio.Semaphore(3)

        async def _process_symbol(symbol: str):
            async with semaphore:
                logger.info("pipeline_started", symbol=symbol)

                # Stage 1: Data collection (non-fatal — downstream uses last-known data)
                try:
                    logger.info("pipeline_step", step=1, action="collect_data", symbol=symbol)
                    await collector.collect_all(symbol)
                except Exception as exc:
                    logger.error("pipeline_stage_failed", step=1, action="collect_data", symbol=symbol, error=str(exc), exc_info=True)

                # Stage 1b: Staleness guard — verify collection actually produced fresh data
                try:
                    from app.repositories.market_data_repo import MarketDataRepository
                    _market_repo = MarketDataRepository(db)
                    _latest = await _market_repo.get_latest(symbol=symbol, timeframe="1h")
                    if _latest:
                        _ts = _latest.get("timestamp")
                        if _ts:
                            if hasattr(_ts, "tzinfo") and _ts.tzinfo is None:
                                _ts = _ts.replace(tzinfo=timezone.utc)
                            _age = (datetime.now(timezone.utc) - _ts).total_seconds()
                            if _age > settings.staleness_market_max_age_seconds:
                                logger.warning(
                                    "pipeline_data_still_stale",
                                    symbol=symbol,
                                    age_seconds=round(_age, 0),
                                    threshold=settings.staleness_market_max_age_seconds,
                                )
                                # Retry collection once with larger limit
                                try:
                                    await collector.collect_market_data(symbol, "1h", 200)
                                    logger.info("pipeline_staleness_retry_completed", symbol=symbol)
                                except Exception as retry_exc:
                                    logger.error("pipeline_staleness_retry_failed", symbol=symbol, error=str(retry_exc))
                            else:
                                logger.info("pipeline_data_fresh", symbol=symbol, age_seconds=round(_age, 0))
                except Exception as guard_exc:
                    logger.debug("pipeline_staleness_guard_error", error=str(guard_exc))

                # Stage 2: Feature engineering (non-fatal — prediction uses last-known features)
                try:
                    logger.info("pipeline_step", step=2, action="compute_features", symbol=symbol)
                    await feature_eng.compute_features(symbol, "1h")
                except Exception as exc:
                    logger.error("pipeline_stage_failed", step=2, action="compute_features", symbol=symbol, error=str(exc), exc_info=True)

                # Stage 3: Prediction (non-fatal — risk eval uses last-known prediction)
                try:
                    logger.info("pipeline_step", step=3, action="run_inference", symbol=symbol, model_type="ensemble")
                    await pred_orch.predict(symbol, "1h", model_type="ensemble")
                except Exception as exc:
                    logger.error("pipeline_stage_failed", step=3, action="run_inference", symbol=symbol, error=str(exc), exc_info=True)

                # Stage 4: Explanations (non-fatal — informational only)
                try:
                    logger.info("pipeline_step", step=4, action="generate_explanations", symbol=symbol, use_shap=True)
                    await explain_orch.explain(symbol, "1h", use_shap=True, use_llm=False)
                except Exception as exc:
                    logger.error("pipeline_stage_failed", step=4, action="generate_explanations", symbol=symbol, error=str(exc), exc_info=True)

                # Stage 5: Risk evaluation — resolve risk_per_trade_pct from user profiles (P0-03)
                try:
                    logger.info("pipeline_step", step=5, action="evaluate_risk", symbol=symbol)
                    current_position = await portfolio_orch.get_position_allocation(symbol)
                    current_exposure_pct = current_position.get("pct_of_portfolio", 0.0) * 100

                    await risk_orch.evaluate(
                        symbol=symbol,
                        timeframe="1h",
                        portfolio_value=portfolio_value,
                        current_exposure_pct=current_exposure_pct,
                        peak_portfolio_value=peak_portfolio_value,
                        current_portfolio_value=portfolio_value,
                        risk_per_trade_pct=risk_per_trade_pct,
                        max_exposure_pct=25.0,
                        max_drawdown_pct=10.0,
                    )
                except Exception as exc:
                    logger.error("pipeline_stage_failed", step=5, action="evaluate_risk", symbol=symbol, error=str(exc), exc_info=True)

                # Stage 6: Alerts (non-fatal)
                try:
                    logger.info("pipeline_step", step=6, action="check_alerts", symbol=symbol)
                    await alert_orch.check_and_broadcast(symbol, "1h")
                except Exception as exc:
                    logger.error("pipeline_stage_failed", step=6, action="check_alerts", symbol=symbol, error=str(exc), exc_info=True)

                # Stage 7: RAG ingestion (optional, non-fatal)
                if settings.scheduler_rag_ingestion_enabled:
                    try:
                        logger.info("pipeline_step", step=7, action="rag_ingestion", symbol=symbol)
                        vector_store, embedding_service = _get_scheduler_rag_dependencies()
                        ingestion_service = RAGIngestionService(
                            db=db,
                            vector_store=vector_store,
                            embedding_service=embedding_service,
                        )
                        ingestion_summary = await ingestion_service.ingest_all(limit_per_collection=1000)
                        logger.info("RAG ingestion completed", **ingestion_summary)
                    except Exception as exc:
                        logger.error("pipeline_stage_failed", step=7, action="rag_ingestion", symbol=symbol, error=str(exc), exc_info=True)
                else:
                    logger.info(
                        "pipeline_step_skipped",
                        step=7,
                        action="rag_ingestion",
                        symbol=symbol,
                        reason="scheduler_rag_ingestion_enabled=false",
                    )

                logger.info("pipeline_completed", symbol=symbol)

        # Run pipeline for all symbols concurrently with rate limits
        tasks = [_process_symbol(sym) for sym in symbols]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    except Exception as exc:
        logger.error("scheduled_job_failed", error=str(exc), exc_info=True)


async def _generate_weekly_analytics_reports():
    """Generate and persist weekly analytics reports for users with completed backtests."""
    if not _chat_idle.is_set():
        try:
            await asyncio.wait_for(_chat_idle.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            logger.info("weekly_report_scheduler_deferred_chat_active")
            return

    try:
        db = get_database()
        if db is None:
            logger.warning("weekly_report_scheduler_skipped_no_db")
            return

        svc = AnalyticsIntelligenceService(db)
        user_ids = await db["backtests"].distinct("user_id", {"status": "completed"})
        generated = 0

        for user_id in user_ids:
            if not user_id:
                continue
            await svc.generate_and_store_weekly_report(
                user_id=str(user_id),
                lookback_days=max(1, int(settings.weekly_report_lookback_days)),
                trigger="scheduled",
            )
            generated += 1

        logger.info("weekly_reports_generated", users=generated)
    except Exception as exc:
        logger.error("weekly_report_scheduler_failed", error=str(exc), exc_info=True)


async def _auto_resolve_decisions_and_dispatch_alerts():
    """Resolve pending decisions from SL/TP and dispatch real confidence alerts."""
    if not _chat_idle.is_set():
        try:
            await asyncio.wait_for(_chat_idle.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            logger.info("decision_automation_scheduler_deferred_chat_active")
            return

    try:
        db = get_database()
        if db is None:
            logger.warning("decision_automation_scheduler_skipped_no_db")
            return

        svc = DecisionEngineService(db)
        pending_user_ids = await db["decision_history"].distinct("user_id", {"outcome": "pending"})
        alert_user_ids = await db["decision_alert_preferences"].distinct("user_id", {"enabled": True})
        user_ids = {str(uid) for uid in pending_user_ids + alert_user_ids if uid}

        resolved_total = 0
        dispatched_total = 0
        users_processed = 0

        for user_id in user_ids:
            resolution = await svc.auto_resolve_pending_outcomes(
                user_id=user_id,
                lookback_hours=settings.decision_outcome_auto_resolve_lookback_hours,
                limit=settings.decision_outcome_auto_resolve_limit,
                trigger="scheduled",
            )
            dispatch = await svc.dispatch_confidence_alerts(
                user_id=user_id,
                limit=100,
                trigger="scheduled",
            )
            resolved_total += int((resolution.get("summary") or {}).get("resolved", 0) or 0)
            dispatched_total += int((dispatch.get("summary") or {}).get("sent", 0) or 0)
            users_processed += 1

        logger.info(
            "decision_automation_scheduler_completed",
            users=users_processed,
            resolved=resolved_total,
            dispatched=dispatched_total,
        )
    except Exception as exc:
        logger.error("decision_automation_scheduler_failed", error=str(exc), exc_info=True)


async def _auto_recalibrate_adaptive_weights():
    """Background task to recalibrate global prediction and risk profiles using accumulated outcomes."""
    if not _chat_idle.is_set():
        try:
            await asyncio.wait_for(_chat_idle.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            logger.info("recalibration_scheduler_deferred_chat_active")
            return

    try:
        db = get_database()
        if db is None:
            return

        svc = DecisionEngineService(db)
        alert_user_ids = await db["decision_alert_preferences"].distinct("user_id", {"enabled": True})
        
        users_processed = 0
        for user_id in alert_user_ids:
            if not user_id: continue
            await svc.recalibrate_adaptive_weights(
                user_id=str(user_id),
                lookback_days=30,
                trigger="scheduled"
            )
            users_processed += 1
            
        logger.info("recalibration_scheduler_completed", users_processed=users_processed)
    except Exception as exc:
        logger.error("recalibration_scheduler_failed", error=str(exc), exc_info=True)


async def _auto_evaluate_predictions():
    """Background task to fetch actual outcomes and grade past predictions, then trigger model health check."""
    if not _chat_idle.is_set():
        try:
            await asyncio.wait_for(_chat_idle.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            logger.info("recalibration_scheduler_deferred_chat_active")
            return

    try:
        db = get_database()
        if db is None:
            return

        engine = MLEngineService(db)
        eval_res = await engine.evaluate_prediction_accuracy(limit=100)
        logger.info("prediction_accuracy_evaluated", results=eval_res)

        health_monitor = ModelHealthMonitor(db)
        health_res = await health_monitor.evaluate_live_health(limit=100)
        logger.info("model_live_health_evaluated", results=health_res)
        ml_governance = MLGovernanceService(db)
        
        symbols = [s.strip() for s in settings.trading_supported_symbols.split(",") if s.strip()]
        if not symbols:
            symbols = ["HBAR/USDT"]
            
        semaphore = asyncio.Semaphore(3)
        async def _eval_symbol(sym: str):
            async with semaphore:
                degradation = await ml_governance.evaluate_offline_online_degradation(symbol=sym, timeframe="1h")
                logger.info("ml_offline_online_validation", symbol=sym, results=degradation)

        tasks = [_eval_symbol(sym) for sym in symbols]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

    except Exception as exc:
        logger.error("prediction_evaluation_scheduler_failed", error=str(exc), exc_info=True)


async def _auto_retrain_models():
    """Automatically retrain ML models periodically (e.g. weekly)."""
    if not _chat_idle.is_set():
        try:
            await asyncio.wait_for(_chat_idle.wait(), timeout=60.0)
        except asyncio.TimeoutError:
            logger.info("auto_retrain_deferred_chat_active")
            return

    try:
        db = get_database()
        if db is None:
            return

        from app.services.ml_engine import MLEngineService
        svc = MLEngineService(db)
        
        symbols = [s.strip() for s in settings.trading_supported_symbols.split(",") if s.strip()]
        if not symbols:
            symbols = ["HBAR/USDT"]
        logger.info("auto_retrain_scheduler_started")
        
        semaphore = asyncio.Semaphore(1) # Training is CPU intensive, run sequentially or max 1
        
        async def _train_symbol(sym: str):
            async with semaphore:
                # We train xgboost and lightgbm
                result = await svc.train(symbol=sym, timeframe="1h")
                logger.info("auto_retrain_completed", symbol=sym, result=result)
        
        tasks = [_train_symbol(sym) for sym in symbols]
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
    except Exception as exc:
        logger.error("auto_retrain_scheduler_failed", error=str(exc), exc_info=True)


async def _auto_retrain_if_no_models():
    """One-time boot check: if no trained models exist, trigger initial training."""
    try:
        db = get_database()
        if db is None:
            return

        # Check if any active models exist with GridFS storage (usable in Docker)
        active_model = await db["model_versions"].find_one({
            "is_active": True,
            "gridfs_id": {"$exists": True, "$ne": None, "$ne": ""},
        })
        if active_model:
            logger.info(
                "initial_training_skipped_models_exist",
                model_id=str(active_model.get("_id", "")),
            )
            return

        logger.info("initial_training_triggered_no_models_found")

        # Ensure we have enough features by force-computing from existing candles
        from app.services.feature_engineering import FeatureEngineeringService
        feature_eng = FeatureEngineeringService(db)
        symbols = [s.strip() for s in settings.trading_supported_symbols.split(",") if s.strip()]
        if not symbols:
            symbols = ["HBAR/USDT"]

        for sym in symbols:
            try:
                result = await feature_eng.compute_features(sym, "1h", lookback=500, force=True)
                logger.info(
                    "initial_training_features_computed",
                    symbol=sym,
                    features_computed=result.get("features_computed", 0),
                )
            except Exception as exc:
                logger.warning("initial_training_feature_computation_failed", symbol=sym, error=str(exc))

        await _auto_retrain_models()
        logger.info("initial_training_completed")
    except Exception as exc:
        logger.error("initial_training_check_failed", error=str(exc), exc_info=True)
    finally:
        # Self-remove: this job only needs to run once
        try:
            scheduler.remove_job("initial_training_check")
        except Exception:
            pass


async def _scheduler_heartbeat():
    """Write a heartbeat document so the staleness watchdog can detect scheduler death."""
    try:
        db = get_database()
        if db is None:
            return
        await db["scheduler_heartbeats"].insert_one({
            "timestamp": datetime.now(timezone.utc),
            "scheduler_id": "apscheduler_main",
        })
        # Keep only the last 100 heartbeats to avoid unbounded growth
        count = await db["scheduler_heartbeats"].count_documents({})
        if count > 100:
            oldest = await db["scheduler_heartbeats"].find(
                {}, sort=[("timestamp", 1)], projection={"_id": 1}
            ).limit(count - 100).to_list(length=count - 100)
            if oldest:
                ids = [doc["_id"] for doc in oldest]
                await db["scheduler_heartbeats"].delete_many({"_id": {"$in": ids}})
    except Exception as exc:
        logger.error("scheduler_heartbeat_failed", error=str(exc))


def start_scheduler():
    """Register jobs and start the scheduler."""
    if not settings.scheduler_enabled:
        logger.info("scheduler_disabled")
        return

    now = datetime.now(timezone.utc)

    scheduler.add_job(
        _collect_compute_predict_explain_risk_alert,
        trigger=IntervalTrigger(minutes=settings.data_collection_interval_minutes),
        id="full_pipeline_job",
        name="Full Pipeline: Collect -> Features -> Predict -> Explain -> Risk -> Alerts",
        replace_existing=True,
        next_run_time=now + timedelta(seconds=10),
    )

    if settings.weekly_report_scheduler_enabled:
        scheduler.add_job(
            _generate_weekly_analytics_reports,
            trigger=CronTrigger(
                day_of_week=settings.weekly_report_scheduler_day_of_week,
                hour=settings.weekly_report_scheduler_hour_utc,
                minute=settings.weekly_report_scheduler_minute_utc,
                timezone="UTC",
            ),
            id="weekly_analytics_report_job",
            name="Weekly analytics report generation",
            replace_existing=True,
        )

    if settings.decision_outcome_scheduler_enabled:
        scheduler.add_job(
            _auto_resolve_decisions_and_dispatch_alerts,
            trigger=IntervalTrigger(minutes=settings.decision_outcome_scheduler_interval_minutes),
            id="decision_automation_job",
            name="Decision Automation: auto-resolve outcomes + dispatch alerts",
            replace_existing=True,
            next_run_time=now + timedelta(seconds=20),
        )
        scheduler.add_job(
            _auto_recalibrate_adaptive_weights,
            trigger=IntervalTrigger(hours=12),
            id="decision_recalibration_job",
            name="Decision Automation: continuous recalibration of weights",
            replace_existing=True,
            next_run_time=now + timedelta(seconds=30),
        )

    # Added Phase 2: Live evaluation job hook
    scheduler.add_job(
        _auto_evaluate_predictions,
        trigger=IntervalTrigger(hours=1),
        id="auto_evaluate_predictions_job",
        name="Auto evaluate predictions and check model health",
        replace_existing=True,
        # Try running soonish after boot, but stagger it
        next_run_time=now + timedelta(seconds=40),
    )

    # Auto retrain every Sunday at midnight globally
    scheduler.add_job(
        _auto_retrain_models,
        trigger=CronTrigger(day_of_week="sun", hour=0, minute=0, timezone="UTC"),
        id="auto_retrain_models_job",
        name="Weekly ML Model Retraining",
        replace_existing=True,
    )

    # Boot-time auto-train: train immediately if no models exist (fresh deploy)
    scheduler.add_job(
        _auto_retrain_if_no_models,
        trigger=IntervalTrigger(seconds=1),
        id="initial_training_check",
        name="Initial Model Training (fresh deploy)",
        replace_existing=True,
        next_run_time=now + timedelta(seconds=90),
        max_instances=1,
    )

    # Scheduler heartbeat — lets the staleness watchdog detect scheduler death
    scheduler.add_job(
        _scheduler_heartbeat,
        trigger=IntervalTrigger(seconds=settings.scheduler_heartbeat_interval_seconds),
        id="scheduler_heartbeat_job",
        name="Scheduler Heartbeat",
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

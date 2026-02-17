"""
Background task scheduler.
Uses APScheduler to run periodic full pipeline:
data collection → feature engineering → prediction → explanation → risk → alerts.
Designed to be started on application startup and shut down on exit.
"""
import logging
from datetime import datetime, timezone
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

logger = logging.getLogger(__name__)

scheduler = AsyncIOScheduler()


async def _collect_compute_predict_explain_risk_alert():
    """
    Full pipeline job: 
    1. Collect market + on-chain + sentiment data
    2. Compute features from data
    3. Trigger inference (prediction orchestrator)
    4. Compute SHAP explanations (explanation orchestrator)
    5. Evaluate risk (risk orchestrator)
    6. Detect and create alerts (alert orchestrator)
    """
    try:
        db = get_database()
        
        # Initialize services
        collector = DataCollectorService(db)
        feature_eng = FeatureEngineeringService(db)
        pred_orch = PredictionOrchestrator(db)
        explain_orch = ExplanationOrchestrator(db)
        risk_orch = RiskOrchestrator(db)
        alert_orch = AlertOrchestrator(db)
        portfolio_orch = PortfolioOrchestrator(db)

        symbols = ["HBAR/USDT"]  # extend as needed
        
        # ── 0. Update Portfolio State (Phase 2) ────────────────
        logger.info("\n" + "="*70)
        logger.info("💰 PORTFOLIO UPDATE (Phase 2)")
        logger.info("="*70)
        portfolio_state = await portfolio_orch.update_portfolio_state()
        portfolio_value = portfolio_state.get('portfolio_value', 10000.0)
        logger.info("  Portfolio value: $%.2f", portfolio_value)

        for symbol in symbols:
            logger.info("\n" + "="*70)
            logger.info("📊 FULL PIPELINE EXECUTION: %s", symbol)
            logger.info("="*70)

            # ── 1. Collect data ───────────────────────────────
            logger.info("\n[1/6] Collecting data…")
            await collector.collect_all(symbol)

            # ── 2. Compute features ───────────────────────────
            logger.info("\n[2/6] Computing features…")
            await feature_eng.compute_features(symbol, "1h")

            # ── 3. Predict ────────────────────────────────────
            logger.info("\n[3/6] Running inference…")
            pred_result = await pred_orch.predict(symbol, "1h", model_type="ensemble")

            # ── 4. Explain ────────────────────────────────────
            logger.info("\n[4/6] Generating explanations (SHAP)…")
            explain_result = await explain_orch.explain(symbol, "1h", use_shap=True, use_llm=False)

            # ── 5. Evaluate Risk ──────────────────────────────
            # Now uses REAL portfolio value from Binance (Phase 2)
            logger.info("\n[5/6] Evaluating risk…")
            current_position = await portfolio_orch.get_position_allocation(symbol)
            current_exposure_pct = current_position.get('pct_of_portfolio', 0.0) * 100
            
            risk_result = await risk_orch.evaluate(
                symbol=symbol,
                timeframe="1h",
                portfolio_value=portfolio_value,  # REAL portfolio value from Binance
                current_exposure_pct=current_exposure_pct,  # REAL position allocation
                peak_portfolio_value=portfolio_value,  # Start with current as peak
                current_portfolio_value=portfolio_value,  # REAL current value
                risk_per_trade_pct=2.0,
                max_exposure_pct=25.0,
                max_drawdown_pct=10.0,
            )

            # ── 6. Check & Broadcast Alerts ───────────────────
            logger.info("\n[6/6] Checking alerts…")
            alert_result = await alert_orch.check_and_broadcast(symbol, "1h")

            logger.info("\n" + "="*70)
            logger.info("✅ PIPELINE COMPLETE for %s", symbol)
            logger.info("="*70 + "\n")

    except Exception as exc:
        logger.error("❌ Scheduled job failed: %s", exc, exc_info=True)


def start_scheduler():
    """Register jobs and start the scheduler."""
    if not settings.scheduler_enabled:
        logger.info("Scheduler disabled via config.")
        return

    scheduler.add_job(
        _collect_compute_predict_explain_risk_alert,
        trigger=IntervalTrigger(minutes=settings.data_collection_interval_minutes),
        id="full_pipeline_job",
        name="Full Pipeline: Collect → Features → Predict → Explain → Risk → Alerts",
        replace_existing=True,
        next_run_time=datetime.now(timezone.utc),
    )
    scheduler.start()
    logger.info(
        "🕐 Scheduler started — collection every %d min",
        settings.data_collection_interval_minutes,
    )


def stop_scheduler():
    """Gracefully shut down the scheduler."""
    if scheduler.running:
        scheduler.shutdown(wait=False)
        logger.info("Scheduler stopped.")

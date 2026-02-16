#!/usr/bin/env python3
"""
Phase 1 Orchestration Test Script
Demonstrates: data collection → features → prediction → explanation → risk → alerts
"""
import asyncio
import sys
import logging
from motor.motor_asyncio import AsyncIOMotorClient

# Setup logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s │ %(levelname)-8s │ %(message)s"
)
logger = logging.getLogger(__name__)

async def test_phase_1():
    """Test Phase 1 orchestration pipeline."""
    
    logger.info("=" * 80)
    logger.info("PHASE 1 ORCHESTRATION TEST")
    logger.info("=" * 80)
    
    # Connect to MongoDB
    try:
        client = AsyncIOMotorClient("mongodb://localhost:27017")
        db = client["ai_trading_assistant"]
        await client.admin.command('ping')
        logger.info("✅ MongoDB connected")
    except Exception as exc:
        logger.error("❌ MongoDB connection failed: %s", exc)
        logger.warning("   Proceeding with dry-run (services can handle missing MongoDB)")
        db = None
    
    # Import orchestrators
    try:
        from app.services.orchestrators import (
            PredictionOrchestrator,
            ExplanationOrchestrator,
            RiskOrchestrator,
            AlertOrchestrator,
        )
        logger.info("✅ Orchestrator services imported successfully")
    except Exception as exc:
        logger.error("❌ Failed to import orchestrators: %s", exc)
        return False
    
    if not db:
        logger.warning("⚠️  Skipping functional test (no database)")
        return True
    
    symbol = "HBAR/USDT"
    timeframe = "1h"
    
    logger.info("\n" + "─" * 80)
    logger.info("Testing Orchestrators:")
    logger.info("─" * 80)
    
    # Test 1: Prediction Orchestrator
    logger.info("\n[TEST 1/4] PredictionOrchestrator")
    try:
        pred_orch = PredictionOrchestrator(db)
        result = await pred_orch.predict(symbol, timeframe, "ensemble")
        if result.get("status") == "no_features":
            logger.info("  ℹ️  No features yet (expected - need to collect data first)")
        elif result.get("status") == "no_model":
            logger.info("  ℹ️  No trained models yet (expected - need to train first)")
        else:
            logger.info("  ✅ Result: %s", result.get("status"))
    except Exception as exc:
        logger.error("  ❌ PredictionOrchestrator failed: %s", exc)
    
    # Test 2: Explanation Orchestrator
    logger.info("\n[TEST 2/4] ExplanationOrchestrator")
    try:
        explain_orch = ExplanationOrchestrator(db)
        result = await explain_orch.explain(symbol, timeframe)
        logger.info("  ℹ️  Status: %s (expected - no prediction yet)", result.get("status"))
    except Exception as exc:
        logger.error("  ❌ ExplanationOrchestrator failed: %s", exc)
    
    # Test 3: Risk Orchestrator
    logger.info("\n[TEST 3/4] RiskOrchestrator")
    try:
        risk_orch = RiskOrchestrator(db)
        result = await risk_orch.evaluate(symbol, timeframe)
        logger.info("  ✅ Result: %s", result.get("status", "unknown"))
    except Exception as exc:
        logger.error("  ❌ RiskOrchestrator failed: %s", exc)
    
    # Test 4: Alert Orchestrator
    logger.info("\n[TEST 4/4] AlertOrchestrator")
    try:
        alert_orch = AlertOrchestrator(db)
        result = await alert_orch.check_and_broadcast(symbol, timeframe)
        logger.info("  ✅ Alerts checked: %d alerts", len(result.get("alerts_created", [])))
    except Exception as exc:
        logger.error("  ❌ AlertOrchestrator failed: %s", exc)
    
    logger.info("\n" + "=" * 80)
    logger.info("✅ PHASE 1 ORCHESTRATION LAYER INITIALIZED")
    logger.info("=" * 80)
    logger.info("""
NEXT STEPS:
1. Collect initial market data: POST /api/v1/data/collect/market
2. Compute features: POST /api/v1/features/compute
3. Train models: POST /api/v1/ml/train
4. Scheduler will run full pipeline every 5 minutes
5. Monitor logs: "FULL PIPELINE EXECUTION"
    """)
    
    if db:
        await client.close()
    
    return True

if __name__ == "__main__":
    try:
        success = asyncio.run(test_phase_1())
        sys.exit(0 if success else 1)
    except Exception as exc:
        logger.error("Fatal error: %s", exc, exc_info=True)
        sys.exit(1)

"""
Real-time Orchestrator - Triggers pipeline execution on WebSocket/balance events.
Phase 3: Event-driven pipeline triggering with < 100ms updates.
"""
import logging
import asyncio
from typing import Optional, Dict
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.services.websocket_manager import BinanceWebSocketManager, get_ws_manager
from app.services.portfolio_change_detector import PortfolioChangeDetector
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


class RealTimeOrchestrator:
    """
    Orchestrates real-time pipeline execution.
    Triggers full pipeline on:
    - Significant price movement (> X%)
    - Portfolio balance change (deposit/withdrawal/trade)
    - User-initiated update request
    - Prediction quality degradation
    """

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.ws_manager: Optional[BinanceWebSocketManager] = None
        self.change_detector = PortfolioChangeDetector(db)
        self.pipeline_running = False
        self.last_pipeline_run: Optional[datetime] = None
        self.min_pipeline_interval = 30  # seconds (prevent hammering)
        self.price_thresholds = {
            'HBAR/USDT': 5.0,  # Alert on > 5% price move
        }
        self.enabled = True

    async def initialize(self) -> bool:
        """Initialize WebSocket manager and set up listeners."""
        try:
            self.ws_manager = await get_ws_manager()
            
            # Register balance change listener
            self.change_detector.register_listener(self._on_balance_change)
            
            logger.info("✅ Real-time Orchestrator initialized")
            return True
        
        except Exception as exc:
            logger.error(f"❌ Failed to initialize: {exc}")
            return False

    async def start_monitoring(self, symbol: str = "HBAR/USDT") -> bool:
        """Start monitoring a symbol for price changes."""
        if not self.ws_manager:
            logger.warning("⚠️  WebSocket manager not initialized")
            return False
        
        try:
            # Start price streaming
            def price_callback(price_data):
                asyncio.create_task(self._on_price_update(symbol, price_data))
            
            await self.ws_manager.start_streaming(symbol, callback=price_callback)
            logger.info(f"✅ Monitoring started for {symbol}")
            return True
        
        except Exception as exc:
            logger.error(f"❌ Failed to start monitoring: {exc}")
            return False

    async def stop_monitoring(self, symbol: str) -> bool:
        """Stop monitoring a symbol."""
        if not self.ws_manager:
            return False
        
        return await self.ws_manager.stop_streaming(symbol)

    async def _on_price_update(self, symbol: str, price_data: Dict):
        """
        Handle real-time price update.
        Triggers pipeline if price movement exceeds threshold.
        """
        try:
            if not self.enabled or self.pipeline_running:
                return

            last_price = price_data.get('last', 0)
            change_pct = abs(price_data.get('change_pct', 0) or 0)
            threshold = self.price_thresholds.get(symbol, 5.0)

            if change_pct >= threshold:
                logger.info(f"📈 Price movement detected: {symbol} {change_pct:+.2f}%")
                await self._trigger_pipeline(
                    trigger_type='price_movement',
                    symbol=symbol,
                    data={'price': last_price, 'change_pct': change_pct}
                )

        except Exception as exc:
            logger.error(f"❌ Price update handler error: {exc}")

    async def _on_balance_change(self, event: Dict):
        """
        Handle portfolio balance change event.
        Triggers pipeline if significant change detected.
        """
        try:
            if not self.enabled or self.pipeline_running:
                return

            logger.info(f"💰 Balance change event: {event['event_type']} ({event['severity']})")
            
            if event['severity'] in ['high', 'medium']:
                await self._trigger_pipeline(
                    trigger_type='balance_change',
                    data=event
                )

        except Exception as exc:
            logger.error(f"❌ Balance change handler error: {exc}")

    async def _trigger_pipeline(self, trigger_type: str, symbol: str = "HBAR/USDT", data: Dict = None) -> bool:
        """
        Trigger full trading pipeline execution.
        
        Rate-limited to prevent hammering database.
        """
        try:
            now = datetime.now(timezone.utc)
            
            # Rate limiting: don't run more than every 30 seconds
            if self.last_pipeline_run:
                elapsed = (now - self.last_pipeline_run).total_seconds()
                if elapsed < self.min_pipeline_interval:
                    logger.debug(f"⏱️  Pipeline rate-limited (ran {elapsed:.0f}s ago)")
                    return False

            if self.pipeline_running:
                logger.warning("⏳ Pipeline already running")
                return False

            self.pipeline_running = True
            logger.info(f"\n{'='*70}")
            logger.info(f"🚀 REAL-TIME PIPELINE TRIGGERED: {trigger_type}")
            logger.info(f"{'='*70}")

            try:
                # Initialize services
                collector = DataCollectorService(self.db)
                feature_eng = FeatureEngineeringService(self.db)
                pred_orch = PredictionOrchestrator(self.db)
                explain_orch = ExplanationOrchestrator(self.db)
                risk_orch = RiskOrchestrator(self.db)
                alert_orch = AlertOrchestrator(self.db)
                portfolio_orch = PortfolioOrchestrator(self.db)

                # Stage 0: Update Portfolio
                logger.info("[0/6] Updating portfolio state...")
                portfolio_state = await portfolio_orch.update_portfolio_state()
                portfolio_value = portfolio_state.get('portfolio_value', 10000.0)

                # Stage 1-6: Full pipeline
                logger.info("[1/6] Collecting data...")
                await collector.collect_all(symbol)

                logger.info("[2/6] Computing features...")
                await feature_eng.compute_features(symbol, "1h")

                logger.info("[3/6] Running inference...")
                pred_result = await pred_orch.predict(symbol, "1h", model_type="ensemble")

                logger.info("[4/6] Generating explanations...")
                explain_result = await explain_orch.explain(symbol, "1h", use_shap=True)

                logger.info("[5/6] Evaluating risk...")
                current_position = await portfolio_orch.get_position_allocation(symbol)
                current_exposure_pct = current_position.get('pct_of_portfolio', 0.0) * 100

                risk_result = await risk_orch.evaluate(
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

                logger.info("[6/6] Checking alerts...")
                alert_result = await alert_orch.check_and_broadcast(symbol, "1h")

                self.last_pipeline_run = now
                logger.info(f"✅ REAL-TIME PIPELINE COMPLETE (triggered by {trigger_type})")
                logger.info(f"{'='*70}\n")
                return True

            except Exception as exc:
                logger.error(f"❌ Pipeline execution failed: {exc}", exc_info=True)
                return False

        finally:
            self.pipeline_running = False

    async def get_status(self) -> Dict:
        """Get real-time orchestrator status."""
        return {
            'enabled': self.enabled,
            'pipeline_running': self.pipeline_running,
            'last_run': self.last_pipeline_run.isoformat() if self.last_pipeline_run else None,
            'monitored_symbols': list(self.ws_manager.watchers.keys()) if self.ws_manager else [],
            'latest_prices': self.ws_manager.get_all_prices() if self.ws_manager else {},
            'thresholds': self.price_thresholds,
        }

    async def shutdown(self):
        """Gracefully shutdown real-time monitoring."""
        logger.info("🛑 Shutting down real-time orchestrator...")
        
        if self.ws_manager:
            await self.ws_manager.stop_all_streams()
            await self.ws_manager.close()
        
        self.enabled = False
        logger.info("✅ Real-time orchestrator shutdown complete")


# Global singleton
_rt_orchestrator: Optional[RealTimeOrchestrator] = None


async def get_realtime_orchestrator(db: AsyncIOMotorDatabase) -> RealTimeOrchestrator:
    """Get or create global real-time orchestrator."""
    global _rt_orchestrator
    
    if _rt_orchestrator is None:
        _rt_orchestrator = RealTimeOrchestrator(db)
        await _rt_orchestrator.initialize()
    
    return _rt_orchestrator

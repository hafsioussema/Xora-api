"""
Real-time Orchestrator - Triggers pipeline execution on WebSocket/balance events.
Phase 3: Event-driven pipeline triggering with < 100ms updates.
"""
import structlog
import asyncio
from typing import Optional, Dict
from datetime import datetime, timezone, timedelta
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.models.decisions import DecisionRecommendRequest
from app.services.decision_engine import DecisionEngineService
from app.services.websocket_manager import BinanceWebSocketManager, get_ws_manager
from app.services.portfolio_change_detector import PortfolioChangeDetector
from app.services.data_collector import DataCollectorService
from app.services.feature_engineering import FeatureEngineeringService
from app.services.macro_alerts import MacroAlertsService
from app.services.orchestrators import (
    PredictionOrchestrator,
    ExplanationOrchestrator,
    RiskOrchestrator,
    AlertOrchestrator,
)
from app.services.orchestrators_portfolio import PortfolioOrchestrator

# ── Risk-tolerance → risk-per-trade mapping (BF-14 / BF-15) ─────────────────
# Maps the trader profile's riskTolerance field to a risk-per-trade percentage.
# Conservative = 1 % | Medium (default) = 2 % | Aggressive = 3 %
_RISK_TOLERANCE_PCT_MAP: Dict[str, float] = {
    "conservative": 1.0,
    "medium":        2.0,
    "aggressive":    3.0,
}

logger = structlog.get_logger(__name__)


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
        self.realtime_enabled = bool(settings.decision_realtime_enabled)
        self.realtime_timeframe = str(settings.decision_realtime_timeframe or "1h")
        self.last_candle_bucket_by_symbol: Dict[str, int] = {}
        self.last_recommendation_refresh_by_key: Dict[str, datetime] = {}
        self.realtime_event_counter_by_key: Dict[str, int] = {}
        self.last_recalibration_by_key: Dict[str, datetime] = {}
        self.last_calibration_refresh_by_key: Dict[str, datetime] = {}
        self.price_thresholds = {
            'HBAR/USDT': 5.0,  # Alert on > 5% price move
        }
        self.enabled = True

    # ── Profile helpers ──────────────────────────────────────────────────────

    async def _resolve_risk_pct_for_users(self, user_ids: list[str]) -> float:
        """
        Return the *average* risk-per-trade % across the active user set.

        When multiple users share the same signal (multi-user real-time mode),
        we average their tolerances so the pipeline uses one representative
        value for position sizing.  Falls back to 2.0 % if DB is unreachable
        or no users are found.
        """
        if not user_ids:
            return 2.0
        try:
            cursor = self.db["users"].find(
                {"_id": {"$in": user_ids}},
                {"riskTolerance": 1},
            )
            docs = await cursor.to_list(length=len(user_ids))
            pcts = [
                _RISK_TOLERANCE_PCT_MAP.get(
                    str(doc.get("riskTolerance") or "medium"), 2.0
                )
                for doc in docs
            ]
            return round(sum(pcts) / len(pcts), 2) if pcts else 2.0
        except Exception:
            logger.debug("risk_pct_resolve_failed — using default 2.0", exc_info=True)
            return 2.0

    @staticmethod
    def _parse_timeframe_seconds(timeframe: str) -> int:
        value = (timeframe or "1h").strip().lower()
        if value.endswith("m"):
            return max(60, int(value[:-1]) * 60)
        if value.endswith("h"):
            return max(60, int(value[:-1]) * 3600)
        if value.endswith("d"):
            return max(60, int(value[:-1]) * 86400)
        return 3600

    def _is_candle_close_trigger(self, symbol: str, timeframe: str) -> bool:
        tf_seconds = self._parse_timeframe_seconds(timeframe)
        now_ts = int(datetime.now(timezone.utc).timestamp())
        bucket = now_ts // tf_seconds
        key = f"{symbol}|{timeframe}"
        previous = self.last_candle_bucket_by_symbol.get(key)
        self.last_candle_bucket_by_symbol[key] = bucket
        if previous is None:
            return False
        return bucket > previous

    async def _build_portfolio_context(self, user_id: str, symbol: str) -> dict:
        portfolio_doc = await self.db["sandbox_portfolios"].find_one({"user_id": user_id}, {"_id": 0})
        if not portfolio_doc:
            return {
                "portfolio_value": 10000.0,
                "current_exposure_pct": 0.0,
                "peak_portfolio_value": 10000.0,
                "current_portfolio_value": 10000.0,
            }

        usdt_balance = float(portfolio_doc.get("usdt_balance", 0.0) or 0.0)
        positions = portfolio_doc.get("positions") or {}
        total_positions_value = 0.0
        for position in positions.values():
            qty = float((position or {}).get("amount", 0.0) or 0.0)
            avg = float((position or {}).get("avg_price", 0.0) or 0.0)
            total_positions_value += max(0.0, qty * avg)
        portfolio_value = max(100.0, usdt_balance + total_positions_value)

        base_asset = symbol.split("/")[0].upper() if "/" in symbol else symbol.upper()
        target_position = positions.get(base_asset) or {}
        target_value = float(target_position.get("amount", 0.0) or 0.0) * float(target_position.get("avg_price", 0.0) or 0.0)
        current_exposure_pct = (target_value / portfolio_value) * 100.0 if portfolio_value > 0 else 0.0

        # Fix peak portfolio value tracking
        stored_peak = float(portfolio_doc.get("peak_portfolio_value", portfolio_value))
        peak_portfolio_value = max(portfolio_value, stored_peak)
        
        if portfolio_value > stored_peak:
            # Update DB asynchronously without blocking
            import asyncio
            asyncio.create_task(
                self.db["sandbox_portfolios"].update_one(
                    {"user_id": user_id},
                    {"$set": {"peak_portfolio_value": peak_portfolio_value}}
                )
            )

        return {
            "portfolio_value": portfolio_value,
            "current_exposure_pct": max(0.0, min(current_exposure_pct, 100.0)),
            "peak_portfolio_value": peak_portfolio_value,
            "current_portfolio_value": portfolio_value,
        }

    async def _run_event_driven_decisions(self, symbol: str, timeframe: str, trigger_type: str) -> None:
        if not self.realtime_enabled:
            return

        user_ids = await self.db["decision_alert_preferences"].distinct("user_id", {"enabled": True})
        max_users = max(1, int(settings.decision_realtime_max_users_per_symbol))
        users = [str(uid) for uid in user_ids if uid][:max_users]
        if not users:
            return

        now = datetime.now(timezone.utc)
        min_refresh = timedelta(seconds=max(1, int(settings.decision_realtime_min_refresh_interval_seconds)))
        recalibration_interval = timedelta(minutes=max(1, int(settings.decision_realtime_recalibration_interval_minutes)))
        calibration_refresh_interval = timedelta(minutes=max(1, int(settings.decision_realtime_calibration_refresh_interval_minutes)))
        recalibration_threshold = max(1, int(settings.decision_realtime_recalibration_event_threshold))
        snapshot_days = max(1, int(settings.decision_realtime_snapshot_days))

        svc = DecisionEngineService(self.db)
        for user_id in users:
            key = f"{user_id}|{symbol}|{timeframe}"
            last_refresh = self.last_recommendation_refresh_by_key.get(key)
            if last_refresh and (now - last_refresh) < min_refresh:
                continue

            ctx = await self._build_portfolio_context(user_id=user_id, symbol=symbol)
            await svc.recommend(
                user_id=user_id,
                body=DecisionRecommendRequest(
                    symbol=symbol,
                    timeframe=timeframe,
                    portfolio_value=ctx["portfolio_value"],
                    current_exposure_pct=ctx["current_exposure_pct"],
                    peak_portfolio_value=ctx["peak_portfolio_value"],
                    current_portfolio_value=ctx["current_portfolio_value"],
                ),
            )
            self.last_recommendation_refresh_by_key[key] = now

            self.realtime_event_counter_by_key[key] = self.realtime_event_counter_by_key.get(key, 0) + 1
            last_recal = self.last_recalibration_by_key.get(key)
            if self.realtime_event_counter_by_key[key] >= recalibration_threshold or (
                last_recal is None or (now - last_recal) >= recalibration_interval
            ):
                recalibration = await svc.recalibrate_adaptive_weights(
                    user_id=user_id,
                    symbol=symbol,
                    timeframe=timeframe,
                    lookback_days=snapshot_days,
                    trigger="event_driven",
                )
                self.realtime_event_counter_by_key[key] = 0
                self.last_recalibration_by_key[key] = now
                if recalibration.get("status") == "ok":
                    await svc._publish_realtime_event(
                        user_id=user_id,
                        event_type="decision_recalibration",
                        payload={
                            "symbol": symbol,
                            "timeframe": timeframe,
                            "trigger": trigger_type,
                            "recalibration": recalibration,
                        },
                    )

            last_cal_refresh = self.last_calibration_refresh_by_key.get(key)
            if last_cal_refresh is None or (now - last_cal_refresh) >= calibration_refresh_interval:
                await svc.refresh_live_calibration_snapshot(
                    user_id=user_id,
                    symbol=symbol,
                    timeframe=timeframe,
                    days=snapshot_days,
                    bins=10,
                    trigger="event_driven",
                )
                self.last_calibration_refresh_by_key[key] = now

    async def initialize(self) -> bool:
        """Initialize WebSocket manager and set up listeners."""
        try:
            self.ws_manager = await get_ws_manager()
            
            # Register balance change listener
            self.change_detector.register_listener(self._on_balance_change)
            
            logger.info(" Real-time Orchestrator initialized")
            return True
        
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Failed to initialize: {exc}")
            return False

    async def start_monitoring(self, symbol: str = "HBAR/USDT") -> bool:
        """Start monitoring a symbol for price changes."""
        if not self.ws_manager:
            logger.warning("  WebSocket manager not initialized")
            return False
        
        try:
            # Start price streaming
            def price_callback(price_data):
                asyncio.create_task(self._on_price_update(symbol, price_data))
            
            await self.ws_manager.start_streaming(symbol, callback=price_callback)
            logger.info(f" Monitoring started for {symbol}")
            return True
        
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Failed to start monitoring: {exc}")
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

            if self.realtime_enabled and self._is_candle_close_trigger(symbol, self.realtime_timeframe):
                logger.info(f" Candle-close trigger detected for {symbol} @ {self.realtime_timeframe}")
                await self._trigger_pipeline(
                    trigger_type='candle_close',
                    symbol=symbol,
                    data={'price': price_data.get('last'), 'timeframe': self.realtime_timeframe}
                )
                return

            last_price = price_data.get('last', 0)
            change_pct = abs(price_data.get('change_pct', 0) or 0)
            threshold = self.price_thresholds.get(symbol, 5.0)

            if change_pct >= threshold:
                logger.info(f" Price movement detected: {symbol} {change_pct:+.2f}%")
                await self._trigger_pipeline(
                    trigger_type='price_movement',
                    symbol=symbol,
                    data={'price': last_price, 'change_pct': change_pct}
                )

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Price update handler error: {exc}")

    async def _on_balance_change(self, event: Dict):
        """
        Handle portfolio balance change event.
        Triggers pipeline if significant change detected.
        """
        try:
            if not self.enabled or self.pipeline_running:
                return

            logger.info(f" Balance change event: {event['event_type']} ({event['severity']})")
            
            if event['severity'] in ['high', 'medium']:
                await self._trigger_pipeline(
                    trigger_type='balance_change',
                    data=event
                )

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error(f" Balance change handler error: {exc}")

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
                    logger.debug(f"  Pipeline rate-limited (ran {elapsed:.0f}s ago)")
                    return False

            if self.pipeline_running:
                logger.warning(" Pipeline already running")
                return False

            self.pipeline_running = True
            logger.info(f"\n{'='*70}")
            logger.info(f" REAL-TIME PIPELINE TRIGGERED: {trigger_type}")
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

                # Resolve risk-per-trade from active users' profile riskTolerance (BF-14)
                active_user_ids = await self.db["decision_alert_preferences"].distinct(
                    "user_id", {"enabled": True}
                )
                risk_per_trade_pct = await self._resolve_risk_pct_for_users(
                    [str(uid) for uid in active_user_ids if uid]
                )
                logger.info(
                    "   risk_per_trade_pct=%.1f%% (from %d active user profiles)",
                    risk_per_trade_pct,
                    len(active_user_ids),
                )

                risk_result = await risk_orch.evaluate(
                    symbol=symbol,
                    timeframe="1h",
                    portfolio_value=portfolio_value,
                    current_exposure_pct=current_exposure_pct,
                    peak_portfolio_value=portfolio_value,
                    current_portfolio_value=portfolio_value,
                    risk_per_trade_pct=risk_per_trade_pct,
                    max_exposure_pct=25.0,
                    max_drawdown_pct=10.0,
                )

                logger.info("[6/6] Checking price & risk alerts...")
                alert_result = await alert_orch.check_and_broadcast(symbol, "1h")

                # Stage [6b/6]: Evaluate macro event alert rules (BF-20)
                # Fire-and-forget — a macro DB miss must never stall the pipeline.
                logger.info("[6b/6] Evaluating macro event rules...")
                try:
                    macro_svc = MacroAlertsService(self.db)
                    macro_alert_ids = await macro_svc.evaluate_rules()
                    if macro_alert_ids:
                        logger.info(
                            "   %d macro alert(s) created: %s",
                            len(macro_alert_ids),
                            macro_alert_ids,
                        )
                    else:
                        logger.debug("    No macro alerts triggered")
                except (Exception, ValueError, TypeError, KeyError) as macro_exc:
                    logger.warning(
                        "    Macro alert evaluation skipped: %s", macro_exc
                    )

                if self.realtime_enabled:
                    await self._run_event_driven_decisions(
                        symbol=symbol,
                        timeframe=self.realtime_timeframe,
                        trigger_type=trigger_type,
                    )

                self.last_pipeline_run = now
                logger.info(f" REAL-TIME PIPELINE COMPLETE (triggered by {trigger_type})")
                logger.info(f"{'='*70}\n")
                return True

            except (Exception, ValueError, TypeError, KeyError) as exc:
                logger.error(f" Pipeline execution failed: {exc}", exc_info=True)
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
        logger.info(" Shutting down real-time orchestrator...")
        
        if self.ws_manager:
            await self.ws_manager.stop_all_streams()
            await self.ws_manager.close()
        
        self.enabled = False
        logger.info(" Real-time orchestrator shutdown complete")


# Global singleton
_rt_orchestrator: Optional[RealTimeOrchestrator] = None
_rt_lock = asyncio.Lock()


async def get_realtime_orchestrator(db: AsyncIOMotorDatabase) -> RealTimeOrchestrator:
    """Get or create global real-time orchestrator."""
    global _rt_orchestrator
    
    async with _rt_lock:
        if _rt_orchestrator is None:
            _rt_orchestrator = RealTimeOrchestrator(db)
            await _rt_orchestrator.initialize()
        
        return _rt_orchestrator

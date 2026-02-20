"""
Orchestrator Services — Bridge components for seamless pipeline execution.
Handles feature→prediction→explanation→risk→alerts flow automatically.
"""
import logging
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.features_repo import FeaturesRepository
from app.repositories.predictions_repo import PredictionsRepository
from app.repositories.explanations_repo import ExplanationsRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from app.repositories.alerts_repo import AlertsRepository
from app.repositories.model_versions_repo import ModelVersionsRepository
from app.services.ml_engine import MLEngineService
from app.services.explanation import ExplanationService
from app.services.risk_management import RiskManagementService
from app.services.shap_explainer import compute_shap_importance
from app.services.ml.inference import load_model
from app.services.indicator_predictor import IndicatorPredictor

logger = logging.getLogger(__name__)


# ─────────────────────────────────────────────────────────────
#  PredictionOrchestrator
# ─────────────────────────────────────────────────────────────

class PredictionOrchestrator:
    """Triggers inference after features are computed."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.ml_engine = MLEngineService(db)
        self.features_repo = FeaturesRepository(db)
        self.predictions_repo = PredictionsRepository(db)
        self.indicator_predictor = IndicatorPredictor(db)

    async def predict(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        model_type: str = "ensemble",
    ) -> dict:
        """
        Prediction pipeline with automatic fallback:
        1. Try ML Engine (trained models)
        2. Fallback to technical indicators (RSI, MACD, Bollinger)
        """
        try:
            logger.info("🤖 PredictionOrchestrator: predicting for %s (%s)", symbol, timeframe)

            # Try ML Engine first (will return no_features/no_model when unavailable)
            result = await self.ml_engine.predict(symbol, timeframe, model_type)

            if result.get("status") == "predicted":
                logger.info("  ✅ ML Prediction: %s (conf=%.0f%%)", result["prediction"], result["confidence"] * 100)
                return result

            logger.info(
                "  ℹ️  ML not available (%s), trying indicator fallback",
                result.get("message", result.get("status", "no model")),
            )

            # Fallback: Use technical indicators from raw candle data
            logger.info("  📊 Using indicator-based prediction for %s", symbol)
            result = await self.indicator_predictor.predict(symbol, timeframe)

            if result.get("status") == "predicted":
                logger.info(
                    "  ✅ Indicator Prediction: %s (conf=%.0f%%)",
                    result["prediction"], result["confidence"] * 100,
                )
            else:
                logger.warning("  ⚠️  Indicator prediction failed: %s", result.get("message", "unknown"))

            return result

        except Exception as exc:
            logger.error("  ❌ PredictionOrchestrator failed: %s", exc, exc_info=True)
            return {"status": "error", "message": str(exc)}


# ─────────────────────────────────────────────────────────────
#  ExplanationOrchestrator
# ─────────────────────────────────────────────────────────────

class ExplanationOrchestrator:
    """Triggers SHAP computation after prediction is created."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.explanation_svc = ExplanationService(db)
        self.explanations_repo = ExplanationsRepository(db)
        self.predictions_repo = PredictionsRepository(db)

    async def explain(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        use_shap: bool = True,
        use_llm: bool = False,
    ) -> dict:
        """
        Triggered automatically after prediction is created.
        Non-blocking — if SHAP fails, still returns cached data.
        """
        try:
            logger.info("📊 ExplanationOrchestrator: explaining %s (%s)", symbol, timeframe)

            # Check if prediction exists
            prediction = await self.predictions_repo.get_latest(symbol, timeframe)
            if not prediction:
                logger.warning("  ⚠️  No prediction found for %s — skipping explanation", symbol)
                return {"status": "no_prediction", "symbol": symbol}

            # Generate explanation via ExplanationService
            result = await self.explanation_svc.explain_prediction(
                symbol, timeframe, use_shap, use_llm, top_k=10
            )

            if result.get("feature_importances"):
                feature_count = len(result["feature_importances"])
                logger.info("  ✅ Explanation generated: %d features ranked", feature_count)
            else:
                logger.warning("  ⚠️  No SHAP values computed (models not available?)")

            return result

        except Exception as exc:
            logger.error("  ❌ ExplanationOrchestrator failed: %s", exc, exc_info=True)
            return {"status": "error", "message": str(exc)}


# ─────────────────────────────────────────────────────────────
#  RiskOrchestrator
# ─────────────────────────────────────────────────────────────

class RiskOrchestrator:
    """Evaluates risk after prediction + features are ready."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.risk_svc = RiskManagementService(db)
        self.predictions_repo = PredictionsRepository(db)
        self.features_repo = FeaturesRepository(db)

    async def evaluate(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        portfolio_value: float = 10000.0,
        current_exposure_pct: float = 0.0,
        peak_portfolio_value: float = 10000.0,
        current_portfolio_value: float = 10000.0,
        risk_per_trade_pct: float = 2.0,
        max_exposure_pct: float = 25.0,
        max_drawdown_pct: float = 10.0,
    ) -> dict:
        """
        Triggered automatically after prediction + features are ready.
        Evaluates position sizing, stop loss, drawdown, and risk score.
        Creates alerts if thresholds breached.
        """
        try:
            logger.info("🛡️  RiskOrchestrator: evaluating %s (%s)", symbol, timeframe)

            # Check prerequisites
            prediction = await self.predictions_repo.get_latest(symbol, timeframe)
            if not prediction:
                logger.warning("  ⚠️  No prediction for risk evaluation — using defaults")

            features_doc = await self.features_repo.get_latest(symbol, timeframe)
            if not features_doc:
                logger.warning("  ⚠️  No features for risk evaluation — using defaults")

            # Evaluate risk
            result = await self.risk_svc.evaluate_risk(
                symbol=symbol,
                timeframe=timeframe,
                portfolio_value=portfolio_value,
                current_exposure_pct=current_exposure_pct,
                peak_portfolio_value=peak_portfolio_value,
                current_portfolio_value=current_portfolio_value,
                risk_per_trade_pct=risk_per_trade_pct,
                max_exposure_pct=max_exposure_pct,
                max_drawdown_pct=max_drawdown_pct,
            )

            if result.get("status") in ["completed", "signal"]:
                alerts_count = len(result.get("alerts_created", []))
                logger.info(
                    "  ✅ Risk evaluated: score=%d, level=%s, %d alerts created",
                    result.get("risk_score", 0),
                    result.get("risk_level", "unknown"),
                    alerts_count,
                )
            else:
                logger.warning("  ⚠️  Risk evaluation: %s", result.get("message", "unknown"))

            return result

        except Exception as exc:
            logger.error("  ❌ RiskOrchestrator failed: %s", exc, exc_info=True)
            return {"status": "error", "message": str(exc)}


# ─────────────────────────────────────────────────────────────
#  AlertOrchestrator
# ─────────────────────────────────────────────────────────────

class AlertOrchestrator:
    """Detects and broadcasts alerts (price crossing, prediction change, etc)."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.predictions_repo = PredictionsRepository(db)
        self.features_repo = FeaturesRepository(db)
        self.alerts_repo = AlertsRepository(db)
        self.risk_signals_repo = RiskSignalsRepository(db)

    async def check_and_broadcast(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
    ) -> dict:
        """
        Detect alert conditions:
        1. Prediction change (bullish → bearish, etc)
        2. Volatility spike (>50% increase)
        3. Risk threshold breaches
        Returns alert list for broadcasting.
        """
        try:
            logger.info("🚨 AlertOrchestrator: checking alerts for %s (%s)", symbol, timeframe)

            alerts_created = []

            # ── 1. Prediction Change ──────────────────────────
            alerts_created.extend(
                await self._detect_prediction_change(symbol, timeframe)
            )

            # ── 2. Volatility Spike ───────────────────────────
            alerts_created.extend(
                await self._detect_volatility_spike(symbol, timeframe)
            )

            # ── 3. Risk Threshold Breach ──────────────────────
            alerts_created.extend(
                await self._detect_risk_threshold_breach(symbol, timeframe)
            )

            if alerts_created:
                logger.info("  ✅ %d alerts detected and stored", len(alerts_created))
            else:
                logger.debug("  ℹ️  No alerts to create")

            return {
                "status": "completed",
                "symbol": symbol,
                "alerts_created": alerts_created,
            }

        except Exception as exc:
            logger.error("  ❌ AlertOrchestrator failed: %s", exc, exc_info=True)
            return {"status": "error", "message": str(exc)}

    async def _detect_prediction_change(self, symbol: str, timeframe: str) -> list[str]:
        """
        Check if prediction changed from previous to current.
        Return alert IDs of any created alerts.
        """
        alerts = []

        try:
            # Get current prediction
            current_pred = await self.predictions_repo.get_latest(symbol, timeframe)
            if not current_pred:
                return alerts

            current_label = current_pred.get("prediction", "neutral")
            current_conf = current_pred.get("confidence", 0.5)

            # Get previous prediction (second latest)
            all_preds = await self.predictions_repo.get_predictions(
                symbol, timeframe, limit=2
            )
            if len(all_preds) < 2:
                return alerts  # No previous prediction to compare

            previous_label = all_preds[1].get("prediction", "neutral")

            # Check if changed
            if current_label != previous_label:
                message = (
                    f"Prediction changed: {previous_label} → {current_label} "
                    f"(confidence: {current_conf:.0%})"
                )
                severity = "high" if current_conf > 0.70 else "warning"
                alert_id = await self._create_alert(
                    symbol, "prediction_change", severity, message
                )
                alerts.append(alert_id)
                logger.info("  🔔 Prediction change alert: %s", alert_id)

        except Exception as exc:
            logger.warning("  ⚠️  Prediction change detection failed: %s", exc)

        return alerts

    async def _detect_volatility_spike(self, symbol: str, timeframe: str) -> list[str]:
        """
        Check if volatility increased > 50% from previous.
        Return alert IDs of any created alerts.
        """
        alerts = []

        try:
            # Get current and previous features
            current_features = await self.features_repo.get_latest(symbol, timeframe)
            if not current_features:
                return alerts

            current_vol = current_features.get("features", {}).get("volatility_20", 0)

            # Get all features and check previous
            all_features = await self.features_repo.get_features(symbol, timeframe, limit=2)
            if len(all_features) < 2:
                return alerts  # No previous data

            previous_vol = all_features[1].get("features", {}).get("volatility_20", current_vol)

            if previous_vol > 0:
                vol_change_pct = ((current_vol - previous_vol) / previous_vol) * 100
                if abs(vol_change_pct) > 50:
                    message = (
                        f"Volatility spike: {previous_vol:.4f} → {current_vol:.4f} "
                        f"({vol_change_pct:+.0f}%)"
                    )
                    severity = "high" if abs(vol_change_pct) > 100 else "warning"
                    alert_id = await self._create_alert(
                        symbol, "volatility_spike", severity, message
                    )
                    alerts.append(alert_id)
                    logger.info("  🔔 Volatility spike alert: %s", alert_id)

        except Exception as exc:
            logger.warning("  ⚠️  Volatility spike detection failed: %s", exc)

        return alerts

    async def _detect_risk_threshold_breach(self, symbol: str, timeframe: str) -> list[str]:
        """
        Check if risk thresholds are breached (high risk score, drawdown, etc).
        Return alert IDs of any created alerts.
        """
        alerts = []

        try:
            # Get latest risk signal
            risk_signal = await self.risk_signals_repo.get_latest(symbol, timeframe)
            if not risk_signal:
                return alerts

            risk_score = risk_signal.get("risk_score", 0)
            risk_level = risk_signal.get("risk_level", "moderate")
            drawdown = risk_signal.get("drawdown", {})
            drawdown_breach = drawdown.get("breach", False)

            # Check extreme risk
            if risk_level == "extreme":
                message = f"Extreme risk detected: risk_score={risk_score:.0f}/100"
                alert_id = await self._create_alert(
                    symbol, "risk_breach", "critical", message
                )
                alerts.append(alert_id)
                logger.info("  🔔 Risk breach alert: %s", alert_id)

            # Check drawdown breach
            if drawdown_breach:
                drawdown_pct = drawdown.get("drawdown_pct", 0)
                max_drawdown = drawdown.get("max_drawdown_pct", 10)
                message = (
                    f"Max drawdown breached: {drawdown_pct:.1f}% "
                    f"(threshold: {max_drawdown}%)"
                )
                alert_id = await self._create_alert(
                    symbol, "drawdown_breach", "critical", message
                )
                alerts.append(alert_id)
                logger.info("  🔔 Drawdown breach alert: %s", alert_id)

        except Exception as exc:
            logger.warning("  ⚠️  Risk threshold detection failed: %s", exc)

        return alerts

    async def _create_alert(
        self, symbol: str, alert_type: str, severity: str, message: str
    ) -> str:
        """Create and store an alert. Return alert ID."""
        from uuid import uuid4

        alert_id = f"alt_{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}_{uuid4().hex[:6]}"
        now_utc = datetime.now(timezone.utc)
        alert_doc = {
            "alert_id": alert_id,
            "type": alert_type,
            "severity": severity,
            "symbol": symbol,
            "message": message,
            "acknowledged": False,
            "timestamp": now_utc,
            "created_at": now_utc,
        }
        await self.alerts_repo.create_alert(alert_doc)
        return alert_id

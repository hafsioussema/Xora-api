"""
Orchestrator Services — Bridge components for seamless pipeline execution.
Handles feature→prediction→explanation→risk→alerts flow automatically.
"""
import structlog
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.features_repo import FeaturesRepository
from app.repositories.predictions_repo import PredictionsRepository
from app.repositories.explanations_repo import ExplanationsRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from app.repositories.alerts_repo import AlertsRepository
from app.repositories.model_versions_repo import ModelVersionsRepository
from app.config import settings
from app.services.ml_engine import MLEngineService
from app.services.explanation import ExplanationService
from app.services.risk_management import RiskManagementService
from app.services.shap_explainer import compute_shap_importance
from app.services.ml.inference import load_model
from app.services.indicator_predictor import IndicatorPredictor

logger = structlog.get_logger(__name__)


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
            logger.info(" PredictionOrchestrator: predicting for %s (%s)", symbol, timeframe)

            # Try ML Engine first (will return no_features/no_model when unavailable)
            ml_result = await self.ml_engine.predict(symbol, timeframe, model_type)

            indicator_result: dict | None = None
            if ml_result.get("status") != "predicted":
                logger.info(
                    "    ML not available (%s), evaluating indicator fallback",
                    ml_result.get("message", ml_result.get("status", "no model")),
                )
                
                # Gate fallback by minimum historical accuracy (P1-07)
                hit_rate = await self._get_indicator_hit_rate(symbol, timeframe)
                if hit_rate < 0.45:
                     logger.warning("    Indicator fallback disabled due to poor historical hit rate (%.2f < The minimum 0.45)", hit_rate)
                     return ml_result # return original failed ML result to halt pipeline
                     
                indicator_result = await self.indicator_predictor.predict(symbol, timeframe)
                if indicator_result.get("status") == "predicted":
                    logger.info(
                        "   Indicator Prediction: %s (conf=%.0f%%) [hit_rate=%.2f]",
                        indicator_result["prediction"], indicator_result["confidence"] * 100, hit_rate
                    )
                else:
                    logger.warning("    Indicator prediction failed: %s", indicator_result.get("message", "unknown"))
                return indicator_result

            ml_prediction = ml_result.get("prediction", "neutral")
            ml_conf = float(ml_result.get("confidence", 0.0) or 0.0)

            should_cross_check = (
                ml_prediction == "neutral"
                or ml_conf < settings.decision_prediction_cross_check_confidence_threshold
                or model_type == "ensemble"
            )

            if should_cross_check:
                indicator_result = await self.indicator_predictor.predict(symbol, timeframe)

            if indicator_result and indicator_result.get("status") == "predicted":
                ind_prediction = indicator_result.get("prediction", "neutral")
                ind_conf = float(indicator_result.get("confidence", 0.0) or 0.0)

                if (
                    ml_prediction == "neutral"
                    and ind_prediction in ("bullish", "bearish")
                    and ind_conf >= settings.decision_prediction_indicator_override_min_confidence
                ):
                    chosen = {
                        **indicator_result,
                        "status": "predicted",
                        "source": "indicator_override",
                        "ml_prediction": ml_prediction,
                        "ml_confidence": ml_conf,
                    }
                    logger.info(
                        "   Override neutral ML with indicator %s (ind=%.0f%%, ml=%.0f%%)",
                        ind_prediction, ind_conf * 100, ml_conf * 100,
                    )
                    return chosen

                if ml_prediction in ("bullish", "bearish") and ind_prediction in ("bullish", "bearish"):
                    if ml_prediction == ind_prediction:
                        blend_total = settings.decision_prediction_ml_blend_weight + settings.decision_prediction_indicator_blend_weight
                        ml_weight = settings.decision_prediction_ml_blend_weight / blend_total if blend_total > 0 else 0.5
                        ind_weight = settings.decision_prediction_indicator_blend_weight / blend_total if blend_total > 0 else 0.5
                        blended_conf = round(min(0.99, (ml_conf * ml_weight + ind_conf * ind_weight)), 4)
                        chosen = {
                            **ml_result,
                            "confidence": blended_conf,
                            "source": "ml_confirmed_by_indicators",
                        }
                        logger.info(
                            "   ML confirmed by indicators: %s (%.0f%%)",
                            ml_prediction, blended_conf * 100,
                        )
                        return chosen

                    if ind_conf - ml_conf >= settings.decision_prediction_conflict_resolution_delta:
                        chosen = {
                            **indicator_result,
                            "status": "predicted",
                            "source": "indicator_stronger_conflict_resolution",
                            "ml_prediction": ml_prediction,
                            "ml_confidence": ml_conf,
                        }
                        logger.info(
                            "   Conflict resolved to indicators: %s (ind=%.0f%% vs ml=%.0f%%)",
                            ind_prediction, ind_conf * 100, ml_conf * 100,
                        )
                        return chosen

            logger.info("   ML Prediction: %s (conf=%.0f%%)", ml_prediction, ml_conf * 100)
            return {**ml_result, "source": "ml"}

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   PredictionOrchestrator failed: %s", exc, exc_info=True)
            return {"status": "error", "message": str(exc)}

    async def _get_indicator_hit_rate(self, symbol: str, timeframe: str) -> float:
        """Compute the empirical rolling hit rate of the indicator fallback from past outcomes."""
        pipeline = [
            {"$match": {
                "recommendation.symbol": symbol,
                "recommendation.timeframe": timeframe,
                "recommendation.source": {"$in": ["indicators", "indicator_override", "indicator_stronger_conflict_resolution"]},
                "outcome": {"$in": ["profit", "loss"]}
            }},
            {"$group": {
                "_id": None,
                "wins": {"$sum": {"$cond": [{"$eq": ["$outcome", "profit"]}, 1, 0]}},
                "total": {"$sum": 1}
            }}
        ]
        
        try:
            cursor = self.db["decision_history"].aggregate(pipeline)
            async for row in cursor:
                total = row.get("total", 0)
                # Require at least 5 samples, otherwise default to 0.50
                if total >= 5:
                    return row.get("wins", 0) / total
        except (Exception, ValueError, TypeError, KeyError) as exc:
             logger.warning("Failed to compute indicator hit rate: %s", exc)
        return 0.50 # Default baseline if history is empty or error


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
            logger.info(" ExplanationOrchestrator: explaining %s (%s)", symbol, timeframe)

            # Check if prediction exists
            prediction = await self.predictions_repo.get_latest(symbol, timeframe)
            if not prediction:
                logger.warning("    No prediction found for %s — skipping explanation", symbol)
                return {"status": "no_prediction", "symbol": symbol}

            # Generate explanation via ExplanationService
            result = await self.explanation_svc.explain_prediction(
                symbol, timeframe, use_shap, use_llm, top_k=10
            )

            if result.get("feature_importances"):
                feature_count = len(result["feature_importances"])
                logger.info("   Explanation generated: %d features ranked", feature_count)
            else:
                logger.warning("    No SHAP values computed (models not available?)")

            return result

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   ExplanationOrchestrator failed: %s", exc, exc_info=True)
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
            logger.info("  RiskOrchestrator: evaluating %s (%s)", symbol, timeframe)

            # Check prerequisites
            prediction = await self.predictions_repo.get_latest(symbol, timeframe)
            if not prediction:
                logger.warning("    No prediction for risk evaluation — using defaults")

            features_doc = await self.features_repo.get_latest(symbol, timeframe)
            if not features_doc:
                logger.warning("    No features for risk evaluation — using defaults")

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
                    "   Risk evaluated: score=%d, level=%s, %d alerts created",
                    result.get("risk_score", 0),
                    result.get("risk_level", "unknown"),
                    alerts_count,
                )
            else:
                logger.warning("    Risk evaluation: %s", result.get("message", "unknown"))

            return result

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   RiskOrchestrator failed: %s", exc, exc_info=True)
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
            logger.info(" AlertOrchestrator: checking alerts for %s (%s)", symbol, timeframe)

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
                logger.info("   %d alerts detected and stored", len(alerts_created))
            else:
                logger.debug("    No alerts to create")

            return {
                "status": "completed",
                "symbol": symbol,
                "alerts_created": alerts_created,
            }

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("   AlertOrchestrator failed: %s", exc, exc_info=True)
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
                logger.info("   Prediction change alert: %s", alert_id)

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("    Prediction change detection failed: %s", exc)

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
                    logger.info("   Volatility spike alert: %s", alert_id)

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("    Volatility spike detection failed: %s", exc)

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
                logger.info("   Risk breach alert: %s", alert_id)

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
                logger.info("   Drawdown breach alert: %s", alert_id)

        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.warning("    Risk threshold detection failed: %s", exc)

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

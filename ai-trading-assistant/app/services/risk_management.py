"""
Risk Management Service
Orchestrates risk evaluation by combining ML predictions, volatility metrics,
and user risk preferences to produce actionable, explainable risk signals.
"""
import logging
import uuid
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.alerts_repo import AlertsRepository
from app.repositories.predictions_repo import PredictionsRepository
from app.repositories.features_repo import FeaturesRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from app.services.risk_calculations import (
    calculate_position_size,
    calculate_stop_loss,
    calculate_allocation,
    calculate_drawdown,
    calculate_risk_score,
)

logger = logging.getLogger(__name__)


class RiskManagementService:
    """Combines predictions + volatility + user profile → risk signals."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.alerts_repo = AlertsRepository(db)
        self.predictions_repo = PredictionsRepository(db)
        self.features_repo = FeaturesRepository(db)
        self.risk_signals_repo = RiskSignalsRepository(db)

    # ── Full Risk Evaluation ─────────────────────────────────

    async def evaluate_risk(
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
        Full risk evaluation pipeline:
        1. Fetch latest prediction + features
        2. Extract volatility and sentiment
        3. Compute all risk components
        4. Store risk signal
        5. Create alerts if thresholds breached
        """
        logger.info("🛡️ Evaluating risk for %s (%s)", symbol, timeframe)
"""
Risk Management Service
Orchestrates risk evaluation by combining ML predictions, volatility metrics,
and user risk preferences to produce actionable, explainable risk signals.
"""
import logging
import uuid
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.alerts_repo import AlertsRepository
from app.repositories.predictions_repo import PredictionsRepository
from app.repositories.features_repo import FeaturesRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from app.services.risk_calculations import (
    calculate_position_size,
    calculate_stop_loss,
    calculate_allocation,
    calculate_drawdown,
    calculate_risk_score,
)

logger = logging.getLogger(__name__)


class RiskManagementService:
    """Combines predictions + volatility + user profile → risk signals."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.alerts_repo = AlertsRepository(db)
        self.predictions_repo = PredictionsRepository(db)
        self.features_repo = FeaturesRepository(db)
        self.risk_signals_repo = RiskSignalsRepository(db)

    # ── Full Risk Evaluation ─────────────────────────────────

    async def evaluate_risk(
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
        Full risk evaluation pipeline:
        1. Fetch latest prediction + features
        2. Extract volatility and sentiment
        3. Compute all risk components
        4. Store risk signal
        5. Create alerts if thresholds breached
        """
        logger.info("🛡️ Evaluating risk for %s (%s)", symbol, timeframe)

        # ── 1. Fetch latest prediction ───────────────────────
        prediction_data = await self._get_prediction(symbol, timeframe)
        prediction = prediction_data["prediction"]
        confidence = prediction_data["confidence"]

        # ── 2. Fetch volatility + sentiment from features ────
        feature_data = await self._get_features(symbol, timeframe)
        volatility = feature_data["volatility"]
        sentiment_score = feature_data["sentiment_score"]
        entry_price = feature_data["close_price"]
        atr_val = feature_data["atr"]

        # ── 3. Compute all risk components ───────────────────

        # Drawdown
        drawdown = calculate_drawdown(
            peak_portfolio_value, current_portfolio_value, max_drawdown_pct
        )

        # Stop loss
        stop_loss = calculate_stop_loss(
            entry_price, volatility, prediction, confidence, atr_val
        )

        # Position sizing
        position_sizing = calculate_position_size(
            portfolio_value, risk_per_trade_pct,
            entry_price, stop_loss["stop_loss_price"],
            max_position_pct=max_exposure_pct,
        )

        # Allocation
        allocation = calculate_allocation(
            prediction, confidence, volatility,
            sentiment_score, current_exposure_pct, max_exposure_pct,
        )

        # Composite risk score
        risk = calculate_risk_score(
            volatility, drawdown["drawdown_pct"], confidence, prediction,
        )

        # ── 4. Build and store risk signal ───────────────────
        now = datetime.now(timezone.utc)
        signal = {
            "timestamp": now,
            "symbol": symbol,
            "timeframe": timeframe,
            "risk_score": risk["risk_score"],
            "risk_level": risk["risk_level"],
            "risk_components": risk["components"],
            "position_sizing": position_sizing,
            "stop_loss": stop_loss,
            "allocation": allocation,
            "drawdown": drawdown,
            "prediction": prediction,
            "confidence": confidence,
            "volatility": volatility,
            "sentiment_score": sentiment_score,
            "entry_price": entry_price,
            "created_at": now,
        }
        await self.risk_signals_repo.save_signal(signal)

        # ── 5. Create alerts if thresholds breached ──────────
        alerts_created = []

        if drawdown["breach"]:
            alert_id = await self._create_alert(
                symbol, "risk_breach", "critical",
                f"Max drawdown breached: {drawdown['drawdown_pct']:.1f}% "
                f"(threshold: {max_drawdown_pct}%)",
                {"drawdown": drawdown},
            )
            alerts_created.append(alert_id)

        if risk["risk_level"] == "extreme":
            alert_id = await self._create_alert(
                symbol, "risk_breach", "high",
                f"Extreme risk level detected: score={risk['risk_score']:.0f}/100",
                {"risk": risk},
            )
            alerts_created.append(alert_id)

        signal["alerts_created"] = alerts_created
        return signal

    # ── Quick Assessment (read-only) ─────────────────────────

    async def get_risk_assessment(self, symbol: str, timeframe: str = "1h") -> dict:
        """Get the latest stored risk signal without computing a new one."""
        latest = await self.risk_signals_repo.get_latest(symbol, timeframe)
        if latest:
            return latest

        # Fallback: return a minimal assessment with current data
        prediction_data = await self._get_prediction(symbol, timeframe)
        feature_data = await self._get_features(symbol, timeframe)

        risk = calculate_risk_score(
            feature_data["volatility"],
            0.0,
            prediction_data["confidence"],
            prediction_data["prediction"],
        )

        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "risk_score": risk["risk_score"],
            "risk_level": risk["risk_level"],
            "prediction": prediction_data["prediction"],
            "confidence": prediction_data["confidence"],
            "volatility": feature_data["volatility"],
            "note": "No stored signal — computed on the fly",
        }

    async def get_risk_history(
        self, symbol: str, timeframe: str = "1h", limit: int = 50
    ) -> list[dict]:
        return await self.risk_signals_repo.get_history(symbol, timeframe, limit=limit)

    async def get_risk_summary(self, symbol: str) -> dict:
        return await self.risk_signals_repo.get_risk_summary(symbol)

    # ── Alert Management ─────────────────────────────────────

    async def list_alerts(self, **kwargs) -> list[dict]:
        return await self.alerts_repo.list_alerts(**kwargs)

    async def acknowledge_alert(self, alert_id: str) -> int:
        return await self.alerts_repo.acknowledge(alert_id)

    # ── Data Helpers ─────────────────────────────────────────

    async def _get_prediction(self, symbol: str, timeframe: str) -> dict:
        """Get latest prediction, with safe defaults if unavailable."""
        try:
            latest = await self.predictions_repo.get_latest(symbol, timeframe)
            if latest:
                return {
                    "prediction": latest.get("prediction", "neutral"),
                    "confidence": latest.get("confidence", 0.5),
                }
        except Exception as exc:
            logger.warning("Could not fetch prediction: %s", exc)
        return {"prediction": "neutral", "confidence": 0.5}

    async def _get_features(self, symbol: str, timeframe: str) -> dict:
        """Extract volatility, sentiment, and close price from latest features."""
        defaults = {"volatility": 0.03, "sentiment_score": 0.0, "close_price": 0.0, "atr": None}
        try:
            latest = await self.features_repo.get_latest(symbol, timeframe)
            if latest:
                feats = latest.get("features", {})
                return {
                    "volatility": feats.get("volatility_20") or defaults["volatility"],
                    "sentiment_score": feats.get("sentiment_score") or 0.0,
                    "close_price": feats.get("close_lag_1") or 0.0,
                    "atr": feats.get("atr_14") or None,
                }
        except Exception as exc:
            logger.warning("Could not fetch features: %s", exc)
        return defaults

    async def _create_alert(
        self, symbol: str, alert_type: str, severity: str,
        message: str, metadata: dict,
    ) -> str:
        """Create a risk alert and return its ID."""
        now_utc = datetime.now(timezone.utc)
        alert_id = f"alt_{now_utc.strftime('%Y%m%d%H%M%S')}_{uuid.uuid4().hex[:6]}"
        await self.alerts_repo.create_alert({
            "alert_id": alert_id,
            "type": alert_type,
            "severity": severity,
            "symbol": symbol,
            "message": message,
            "metadata": metadata,
            "acknowledged": False,
            "timestamp": now_utc,
            "created_at": now_utc,
        })
        logger.warning("🚨 Alert created: %s — %s", alert_id, message)
        return alert_id

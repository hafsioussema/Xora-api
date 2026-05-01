import structlog
from datetime import datetime, timezone
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.services.decision_event_bus import get_decision_event_bus
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.decision_history_repo import DecisionHistoryRepository
from app.services.orchestrators import PredictionOrchestrator, RiskOrchestrator
from app.services.compliance_guard import ComplianceGuardService

from .recalibration import DecisionRecalibrationMixin
from .recommendation import DecisionRecommendationMixin
from .calibration_reporting import DecisionCalibrationReportingMixin
from .alert_delivery import DecisionAlertDeliveryMixin
from .auto_resolution import DecisionAutoResolutionMixin
from .explainability import DecisionExplainabilityMixin

logger = structlog.get_logger(__name__)


class DecisionEngineService(
    DecisionRecalibrationMixin,
    DecisionRecommendationMixin,
    DecisionCalibrationReportingMixin,
    DecisionAlertDeliveryMixin,
    DecisionAutoResolutionMixin,
    DecisionExplainabilityMixin,
):
    """
    Builds recommendations and stores decision audit history.
    This class is a Facade that inherits its core logic from specialized Mixins.
    """

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.config = settings.get_decision_engine_config()
        self.market_repo = MarketDataRepository(db)
        self.prediction_orchestrator = PredictionOrchestrator(db)
        self.risk_orchestrator = RiskOrchestrator(db)
        self.history_repo = DecisionHistoryRepository(db)
        self.compliance_guard = ComplianceGuardService()

    async def _publish_realtime_event(self, user_id: str, event_type: str, payload: dict) -> None:
        try:
            bus = get_decision_event_bus()
            await bus.publish(
                user_id=user_id,
                event={
                    "type": "decision_event",
                    "event_type": event_type,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": payload,
                },
            )
        except Exception:
            logger.warning("decision_realtime_event_publish_failed", exc_info=True)

    @staticmethod
    def _clamp(value: float, low: float, high: float) -> float:
        return max(low, min(value, high))

    @staticmethod
    def _to_utc(value: datetime | str | None) -> datetime | None:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if isinstance(value, str):
            try:
                raw = value.replace("Z", "+00:00")
                parsed = datetime.fromisoformat(raw)
                return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except Exception as _exc:
                logger.debug("Silenced exception", exc_info=True)
                return None
        return None

    @staticmethod
    def _safe_float(value: object) -> float | None:
        try:
            if value is None:
                return None
            return float(value)
        except Exception as _exc:
            logger.debug("Silenced exception", exc_info=True)
            return None

    async def refresh_live_calibration_snapshot(
        self,
        user_id: str,
        symbol: str,
        timeframe: str,
        days: int = 30,
        bins: int = 10,
        trigger: str = "event_driven",
    ) -> dict:
        calibration = await self.get_confidence_calibration_report(
            user_id=user_id,
            days=days,
            symbol=symbol,
            timeframe=timeframe,
            bins=bins,
        )
        drift = await self.get_confidence_drift_monitor(
            user_id=user_id,
            days=max(14, days * 2),
            symbol=symbol,
            timeframe=timeframe,
            bins=bins,
        )
        payload = {
            "symbol": symbol,
            "timeframe": timeframe,
            "trigger": trigger,
            "calibration": calibration,
            "drift": drift,
        }
        await self._publish_realtime_event(
            user_id=user_id,
            event_type="decision_calibration_refresh",
            payload=payload,
        )
        return payload

"""
Risk Management Router
"""
import structlog

from fastapi import APIRouter, Depends, Query, HTTPException
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_authenticated_user_id, get_database
from app.services.risk_management import RiskManagementService
from app.models.risk_signals import RiskEvaluateRequest

logger = structlog.get_logger(__name__)

router = APIRouter(
    prefix="/api/v1/risk",
    tags=["Risk Management"],
    dependencies=[Depends(get_authenticated_user_id)],
)


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> RiskManagementService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return RiskManagementService(db)


# ── Risk Evaluation ──────────────────────────────────────────

@router.post("/evaluate")
async def evaluate_risk(
    body: RiskEvaluateRequest,
    svc: RiskManagementService = Depends(_service),
):
    """
    Full risk evaluation: position sizing, stop loss, allocation,
    drawdown check, and composite risk score.
    """
    try:
        return await svc.evaluate_risk(
            symbol=body.symbol,
            timeframe=body.timeframe,
            portfolio_value=body.portfolio_value,
            current_exposure_pct=body.current_exposure_pct,
            peak_portfolio_value=body.peak_portfolio_value,
            current_portfolio_value=body.current_portfolio_value,
            risk_per_trade_pct=body.risk_per_trade_pct,
            max_exposure_pct=body.max_exposure_pct,
            max_drawdown_pct=body.max_drawdown_pct,
        )
    except HTTPException:
        raise
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(
            "risk_evaluate_failed",
            exc_info=True,
            extra={"symbol": body.symbol, "timeframe": body.timeframe},
        )
        raise HTTPException(status_code=502, detail="Risk engine unavailable") from exc


@router.get("/assessment/{symbol:path}")
async def get_risk_assessment(
    symbol: str,
    timeframe: str = Query(default="1h"),
    svc: RiskManagementService = Depends(_service),
):
    """Get the latest stored risk assessment (no computation)."""
    try:
        return await svc.get_risk_assessment(symbol, timeframe)
    except HTTPException:
        raise
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(
            "risk_assessment_failed",
            exc_info=True,
            extra={"symbol": symbol, "timeframe": timeframe},
        )
        raise HTTPException(status_code=502, detail="Risk assessment unavailable") from exc


@router.get("/history/{symbol:path}")
async def get_risk_history(
    symbol: str,
    timeframe: str = Query(default="1h"),
    limit: int = Query(default=50, le=500),
    svc: RiskManagementService = Depends(_service),
):
    """Get historical risk signals."""
    return await svc.get_risk_history(symbol, timeframe, limit)


@router.get("/summary/{symbol:path}")
async def get_risk_summary(
    symbol: str,
    svc: RiskManagementService = Depends(_service),
):
    """Get risk level distribution summary."""
    return await svc.get_risk_summary(symbol)


# ── Alerts ───────────────────────────────────────────────────

@router.get("/alerts")
async def list_alerts(
    symbol: str | None = Query(default=None),
    severity: str | None = Query(default=None),
    acknowledged: bool | None = Query(default=None),
    limit: int = Query(default=50, le=200),
    svc: RiskManagementService = Depends(_service),
):
    """List risk alerts."""
    try:
        return await svc.list_alerts(
            symbol=symbol,
            severity=severity,
            acknowledged=acknowledged,
            limit=limit,
        )
    except HTTPException:
        raise
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.error(
            "risk_alerts_list_failed",
            exc_info=True,
            extra={"symbol": symbol, "severity": severity, "limit": limit},
        )
        raise HTTPException(status_code=502, detail="Risk alerts unavailable") from exc


@router.patch("/alerts/{alert_id}/acknowledge")
async def acknowledge_alert(
    alert_id: str,
    svc: RiskManagementService = Depends(_service),
):
    """Acknowledge a risk alert."""
    modified = await svc.acknowledge_alert(alert_id)
    return {"alert_id": alert_id, "acknowledged": modified > 0}

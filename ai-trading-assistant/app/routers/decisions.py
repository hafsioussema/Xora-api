"""
Decision Engine Router
Builds and returns trade recommendations from prediction + risk + portfolio context.
"""
import logging
import re
import time
from collections import defaultdict, deque
import asyncio

from fastapi import APIRouter, Depends, HTTPException, Query
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings
from app.dependencies import get_authenticated_user_id, get_database
from app.models.decisions import (
    ConfidenceAlertPreferences,
    DecisionOutcomeUpdateRequest,
    DecisionRecommendRequest,
)
from app.services.decision_engine import DecisionEngineService

logger = logging.getLogger(__name__)

DECISION_ENGINE_CONFIG = settings.get_decision_engine_config()
ALLOWED_TIMEFRAMES = set(DECISION_ENGINE_CONFIG.allowed_timeframes)
SYMBOL_PATTERN = re.compile(r"^[A-Z0-9]{2,12}/[A-Z0-9]{2,12}$")
_recommend_rate_windows: dict[str, deque[float]] = defaultdict(deque)
_recommend_rate_lock = asyncio.Lock()

router = APIRouter(
    prefix="/api/v1/decisions",
    tags=["Decision Engine"],
    dependencies=[Depends(get_authenticated_user_id)],
)


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> DecisionEngineService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return DecisionEngineService(db)


def _normalize_symbol(raw_symbol: str) -> str:
    symbol = (raw_symbol or "").strip().upper()
    if not symbol:
        raise HTTPException(status_code=400, detail="symbol is required")
    if "/" not in symbol:
        symbol = f"{symbol}/USDT"
    if not SYMBOL_PATTERN.match(symbol):
        raise HTTPException(
            status_code=400,
            detail="Invalid symbol format. Expected BASE/QUOTE (e.g., BTC/USDT)",
        )
    return symbol


def _validate_timeframe(raw_timeframe: str) -> str:
    timeframe = (raw_timeframe or "").strip().lower()
    if timeframe not in ALLOWED_TIMEFRAMES:
        allowed = ", ".join(sorted(ALLOWED_TIMEFRAMES))
        raise HTTPException(
            status_code=400,
            detail=f"Invalid timeframe '{raw_timeframe}'. Allowed: {allowed}",
        )
    return timeframe


def _decision_http_error(status_code: int, code: str, message: str, details: dict | None = None) -> HTTPException:
    payload: dict = {
        "code": code,
        "message": message,
    }
    if details:
        payload["details"] = details
    return HTTPException(status_code=status_code, detail=payload)


async def _enforce_recommend_rate_limit(user_id: str) -> None:
    max_requests = int(settings.decision_recommend_rate_limit_requests)
    window_seconds = int(settings.decision_recommend_rate_limit_window_seconds)
    now = time.monotonic()

    async with _recommend_rate_lock:
        user_window = _recommend_rate_windows[user_id]
        while user_window and (now - user_window[0]) > window_seconds:
            user_window.popleft()

        if len(user_window) >= max_requests:
            retry_after = int(max(1, window_seconds - (now - user_window[0])))
            raise _decision_http_error(
                429,
                "DECISION_RATE_LIMIT_EXCEEDED",
                "Too many recommendation requests. Please retry later.",
                {
                    "retry_after_seconds": retry_after,
                    "window_seconds": window_seconds,
                    "max_requests": max_requests,
                },
            )

        user_window.append(now)


@router.get("/config")
async def get_decision_engine_config():
    """Return active decision engine configuration for UI/debug purposes."""
    return {
        "status": "ok",
        "config": DECISION_ENGINE_CONFIG.model_dump(mode="json"),
    }


@router.post("/recommend")
async def recommend_trade(
    body: DecisionRecommendRequest,
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Return a recommendation and store it in decision history."""
    try:
        await _enforce_recommend_rate_limit(user_id)
        body.symbol = _normalize_symbol(body.symbol)
        body.timeframe = _validate_timeframe(body.timeframe)
        return await svc.recommend(user_id=user_id, body=body)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error(
            "decision_recommend_failed",
            exc_info=True,
            extra={"symbol": body.symbol, "timeframe": body.timeframe},
        )
        raise _decision_http_error(502, "DECISION_RECOMMEND_UNAVAILABLE", "Decision engine unavailable") from exc


@router.get("/history")
async def get_decision_history(
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """List latest recommendations for the authenticated user."""
    try:
        symbol_normalized = _normalize_symbol(symbol) if symbol else None
        timeframe_validated = _validate_timeframe(timeframe) if timeframe else None
        rows = await svc.list_history(
            user_id=user_id,
            limit=limit,
            symbol=symbol_normalized,
            timeframe=timeframe_validated,
            cursor=cursor,
        )
        return {
            "status": "ok",
            "count": len(rows.get("items", [])),
            "items": rows.get("items", []),
            "next_cursor": rows.get("next_cursor"),
            "has_more": bool(rows.get("has_more", False)),
        }
    except ValueError as exc:
        raise _decision_http_error(400, "DECISION_HISTORY_INVALID_CURSOR", "Invalid history cursor") from exc
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("decision_history_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_HISTORY_UNAVAILABLE", "Decision history unavailable") from exc


@router.patch("/outcome/{decision_id}")
async def update_decision_outcome(
    decision_id: str,
    body: DecisionOutcomeUpdateRequest,
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Update a decision outcome by decision_id (signal_id)."""
    try:
        result = await svc.record_outcome(
            user_id=user_id,
            decision_id=decision_id,
            payload=body,
        )
        if result.get("status") == "not_found":
            raise _decision_http_error(404, "DECISION_NOT_FOUND", f"Decision '{decision_id}' not found")
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("decision_outcome_update_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_OUTCOME_UPDATE_UNAVAILABLE", "Decision outcome update unavailable") from exc


@router.get("/signal-quality-report")
async def get_signal_quality_report(
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Get P1 feedback quality report (what worked / failed) by signal type."""
    try:
        symbol_normalized = _normalize_symbol(symbol) if symbol else None
        timeframe_validated = _validate_timeframe(timeframe) if timeframe else None
        return await svc.get_signal_quality_report(
            user_id=user_id,
            symbol=symbol_normalized,
            timeframe=timeframe_validated,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("signal_quality_report_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_SIGNAL_QUALITY_UNAVAILABLE", "Signal quality report unavailable") from exc


@router.post("/adaptive-weights/recalibrate")
async def recalibrate_adaptive_weights(
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    lookback_days: int = Query(default=30, ge=1, le=180),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Run heuristic auto-recalibration of decision blending weights."""
    try:
        symbol_normalized = _normalize_symbol(symbol) if symbol else None
        timeframe_validated = _validate_timeframe(timeframe) if timeframe else None
        return await svc.recalibrate_adaptive_weights(
            user_id=user_id,
            symbol=symbol_normalized,
            timeframe=timeframe_validated,
            lookback_days=lookback_days,
            trigger="manual",
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("decision_adaptive_weights_recalibration_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_ADAPTIVE_RECALIBRATION_UNAVAILABLE", "Adaptive recalibration unavailable") from exc


            from opentelemetry import trace

@router.get("/adaptive-weights")
async def get_adaptive_weights(
    symbol: str = Query(default="BTC/USDT"),
    timeframe: str = Query(default="1h"),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Get active adaptive decision blending weights for symbol/timeframe."""
    try:
        return await svc.get_adaptive_weights(
            user_id=user_id,
            symbol=_normalize_symbol(symbol),
            tracer = trace.get_tracer(__name__)
            timeframe=_validate_timeframe(timeframe),
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("decision_adaptive_weights_get_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_ADAPTIVE_WEIGHTS_UNAVAILABLE", "Adaptive weights unavailable") from exc


                    span = trace.get_current_span()
                    span.set_attribute("user_id", user_id)
                    span.set_attribute("symbol", body.symbol)
                    span.set_attribute("timeframe", body.timeframe)
                    span.set_attribute("route", "/api/v1/decisions/recommend")

@router.get("/what-worked-failed")
async def get_what_worked_failed_dashboard(
    days: int = Query(default=30, ge=1, le=365),
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    limit: int = Query(default=15, ge=3, le=50),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Pattern-centric dashboard of what worked and failed with period drill-down."""
    try:
        symbol_normalized = _normalize_symbol(symbol) if symbol else None
        timeframe_validated = _validate_timeframe(timeframe) if timeframe else None
        return await svc.get_what_worked_failed_dashboard(
                    span = trace.get_current_span()
                    span.set_attribute("user_id", user_id)
                    span.set_attribute("decision_id", decision_id)
                    span.set_attribute("route", f"/api/v1/decisions/history/{decision_id}/outcome")

            user_id=user_id,
            days=days,
            symbol=symbol_normalized,
            timeframe=timeframe_validated,
            limit=limit,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("decision_what_worked_failed_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_WORKED_FAILED_UNAVAILABLE", "What worked/failed dashboard unavailable") from exc


@router.get("/explainability/{decision_id}")
async def get_decision_explainability_standard(
    decision_id: str,
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Return standardized explainability format: why now / why size / why risk."""
    try:
        result = await svc.get_explainability_standard(
            user_id=user_id,
            decision_id=decision_id,
        )
        if result.get("status") == "not_found":
            raise _decision_http_error(404, "DECISION_NOT_FOUND", f"Decision '{decision_id}' not found")
        return result
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("decision_explainability_standard_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_EXPLAINABILITY_UNAVAILABLE", "Decision explainability unavailable") from exc


@router.get("/confidence-alerts/preferences")
async def get_confidence_alert_preferences(
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Get personalized confidence alert preferences."""
    try:
        return await svc.get_confidence_alert_preferences(user_id=user_id)
    except Exception as exc:
        logger.error("confidence_alert_preferences_get_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_ALERT_PREFERENCES_UNAVAILABLE", "Confidence alert preferences unavailable") from exc


@router.put("/confidence-alerts/preferences")
async def update_confidence_alert_preferences(
    body: ConfidenceAlertPreferences,
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Update personalized confidence alert preferences."""
    try:
        if body.symbol:
            body.symbol = _normalize_symbol(body.symbol)
        if body.timeframe:
            body.timeframe = _validate_timeframe(body.timeframe)
        return await svc.update_confidence_alert_preferences(user_id=user_id, preferences=body)
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("confidence_alert_preferences_update_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_ALERT_PREFERENCES_UPDATE_UNAVAILABLE", "Confidence alert preferences update unavailable") from exc


@router.get("/confidence-alerts")
async def list_confidence_alerts(
    limit: int = Query(default=20, ge=1, le=200),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """List personalized confidence threshold alerts from decision history."""
    try:
        return await svc.get_confidence_alerts(user_id=user_id, limit=limit)
    except Exception as exc:
        logger.error("confidence_alerts_list_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_CONFIDENCE_ALERTS_UNAVAILABLE", "Confidence alerts unavailable") from exc


@router.get("/confidence-alerts/delivery-log")
async def get_confidence_alert_delivery_log(
    limit: int = Query(default=100, ge=1, le=500),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """List alert delivery attempts across channels for traceability/audit."""
    try:
        return await svc.get_alert_delivery_log(user_id=user_id, limit=limit)
    except Exception as exc:
        logger.error("confidence_alert_delivery_log_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_ALERT_DELIVERY_LOG_UNAVAILABLE", "Alert delivery log unavailable") from exc


@router.post("/outcomes/auto-resolve")
async def auto_resolve_pending_outcomes(
    lookback_hours: int = Query(default=72, ge=1, le=720),
    limit: int = Query(default=300, ge=1, le=5000),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Manually trigger automatic pending outcome resolution via SL/TP hit logic."""
    try:
        return await svc.auto_resolve_pending_outcomes(
            user_id=user_id,
            lookback_hours=lookback_hours,
            limit=limit,
            trigger="manual",
        )
    except Exception as exc:
        logger.error("decision_auto_resolve_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_AUTO_RESOLVE_UNAVAILABLE", "Automatic outcome resolution unavailable") from exc


@router.post("/confidence-alerts/dispatch")
async def dispatch_confidence_alerts(
    limit: int = Query(default=100, ge=1, le=500),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Manually trigger real alert dispatch across configured channels with retries."""
    try:
        return await svc.dispatch_confidence_alerts(
            user_id=user_id,
            limit=limit,
            trigger="manual",
        )
    except Exception as exc:
        logger.error("decision_alert_dispatch_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_ALERT_DISPATCH_UNAVAILABLE", "Confidence alert dispatch unavailable") from exc


@router.get("/operations/metrics")
async def get_decision_operational_metrics(
    hours: int = Query(default=24, ge=1, le=720),
    limit: int = Query(default=100, ge=1, le=500),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Operational metrics for automation and real alert delivery success/failure."""
    try:
        return await svc.get_operational_metrics(
            user_id=user_id,
            hours=hours,
            limit=limit,
        )
    except Exception as exc:
        logger.error("decision_operational_metrics_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_OPERATIONAL_METRICS_UNAVAILABLE", "Decision operational metrics unavailable") from exc


@router.get("/confidence/calibration")
async def get_confidence_calibration(
    days: int = Query(default=30, ge=1, le=365),
    bins: int = Query(default=10, ge=3, le=20),
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Confidence calibration curve and expected calibration error report."""
    try:
        symbol_normalized = _normalize_symbol(symbol) if symbol else None
        timeframe_validated = _validate_timeframe(timeframe) if timeframe else None
        return await svc.get_confidence_calibration_report(
            user_id=user_id,
            days=days,
            bins=bins,
            symbol=symbol_normalized,
            timeframe=timeframe_validated,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("confidence_calibration_report_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_CONFIDENCE_CALIBRATION_UNAVAILABLE", "Confidence calibration report unavailable") from exc


@router.get("/confidence/drift")
async def get_confidence_drift(
    days: int = Query(default=60, ge=14, le=365),
    bins: int = Query(default=10, ge=3, le=20),
    symbol: str | None = Query(default=None),
    timeframe: str | None = Query(default=None),
    user_id: str = Depends(get_authenticated_user_id),
    svc: DecisionEngineService = Depends(_service),
):
    """Monitor confidence calibration drift between baseline and recent windows."""
    try:
        symbol_normalized = _normalize_symbol(symbol) if symbol else None
        timeframe_validated = _validate_timeframe(timeframe) if timeframe else None
        return await svc.get_confidence_drift_monitor(
            user_id=user_id,
            days=days,
            bins=bins,
            symbol=symbol_normalized,
            timeframe=timeframe_validated,
        )
    except HTTPException:
        raise
    except Exception as exc:
        logger.error("confidence_drift_monitor_failed", exc_info=True)
        raise _decision_http_error(502, "DECISION_CONFIDENCE_DRIFT_UNAVAILABLE", "Confidence drift monitor unavailable") from exc

"""Custom alerts router (user-defined price and MA crossover alerts)."""
from fastapi import APIRouter, Depends, HTTPException, Query

from app.dependencies import get_authenticated_user_id, get_database
from app.models.alerts import CustomAlertCreateRequest
from app.services.custom_alerts import CustomAlertsService
from app.services.macro_alerts import MacroAlertsService

router = APIRouter(prefix="/api/v1/alerts", tags=["Custom Alerts"])


def _service(db = Depends(get_database)) -> CustomAlertsService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return CustomAlertsService(db)


def _macro_service(db = Depends(get_database)) -> MacroAlertsService:
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")
    return MacroAlertsService(db)


@router.post("/custom")
async def create_custom_alert(
    body: CustomAlertCreateRequest,
    user_id: str = Depends(get_authenticated_user_id),
    svc: CustomAlertsService = Depends(_service),
):
    # Basic condition validation per rule type
    condition = body.condition or {}
    if body.rule_type == "price_threshold":
        if "threshold" not in condition or "direction" not in condition:
            raise HTTPException(status_code=400, detail="price_threshold requires condition.threshold and condition.direction")
        if str(condition.get("direction")) not in {"above", "below"}:
            raise HTTPException(status_code=400, detail="condition.direction must be 'above' or 'below'")
    elif body.rule_type == "ma_crossover":
        if "fast_period" not in condition or "slow_period" not in condition or "direction" not in condition:
            raise HTTPException(status_code=400, detail="ma_crossover requires fast_period, slow_period, direction")
        if str(condition.get("direction")) not in {"bullish", "bearish"}:
            raise HTTPException(status_code=400, detail="condition.direction must be 'bullish' or 'bearish'")

    rule = await svc.create_rule(
        user_id=user_id,
        name=body.name,
        symbol=body.symbol,
        timeframe=body.timeframe,
        rule_type=body.rule_type,
        condition=condition,
        severity=body.severity,
    )
    return {"status": "created", "rule": rule}


@router.get("/custom")
async def list_custom_alerts(
    active_only: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
    user_id: str = Depends(get_authenticated_user_id),
    svc: CustomAlertsService = Depends(_service),
):
    rules = await svc.list_rules(user_id=user_id, active_only=active_only, limit=limit)
    return {"status": "ok", "items": rules}


@router.get("/feed")
async def list_alert_feed(
    acknowledged: bool | None = Query(default=None),
    limit: int = Query(default=100, ge=1, le=500),
    user_id: str = Depends(get_authenticated_user_id),
    svc: CustomAlertsService = Depends(_service),
):
    alerts = await svc.list_user_alerts(user_id=user_id, limit=limit, acknowledged=acknowledged)
    return {"status": "ok", "items": alerts}


@router.post("/evaluate")
async def evaluate_custom_alerts(
    symbol: str = Query(default="HBAR/USDT"),
    timeframe: str = Query(default="1h"),
    _user_id: str = Depends(get_authenticated_user_id),
    svc: CustomAlertsService = Depends(_service),
):
    triggered = await svc.evaluate_symbol(symbol=symbol, timeframe=timeframe)
    return {"status": "ok", "triggered_alert_ids": triggered, "count": len(triggered)}


@router.patch("/{alert_id}/acknowledge")
async def acknowledge_alert(
    alert_id: str,
    user_id: str = Depends(get_authenticated_user_id),
    svc: CustomAlertsService = Depends(_service),
):
    modified = await svc.acknowledge_user_alert(user_id=user_id, alert_id=alert_id)
    return {"status": "ok", "alert_id": alert_id, "acknowledged": modified > 0}


@router.post("/macro/rules")
async def create_macro_alert_rule(
    name: str,
    countries: str = Query(default="GLOBAL"),
    min_impact: str = Query(default="medium"),
    keywords: str = Query(default=""),
    minutes_before: int = Query(default=30, ge=0, le=1440),
    severity: str = Query(default="high"),
    user_id: str = Depends(get_authenticated_user_id),
    svc: MacroAlertsService = Depends(_macro_service),
):
    country_items = [c.strip().upper() for c in countries.split(",") if c.strip()]
    keyword_items = [k.strip() for k in keywords.split(",") if k.strip()]
    if min_impact not in {"low", "medium", "high"}:
        raise HTTPException(status_code=400, detail="min_impact must be low|medium|high")

    rule = await svc.create_rule(
        user_id=user_id,
        name=name,
        countries=country_items,
        min_impact=min_impact,
        keywords=keyword_items,
        minutes_before=minutes_before,
        severity=severity,
    )
    return {"status": "created", "rule": rule}


@router.get("/macro/rules")
async def list_macro_alert_rules(
    active_only: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
    user_id: str = Depends(get_authenticated_user_id),
    svc: MacroAlertsService = Depends(_macro_service),
):
    items = await svc.list_rules(user_id=user_id, active_only=active_only, limit=limit)
    return {"status": "ok", "items": items}


@router.post("/macro/evaluate")
async def evaluate_macro_alert_rules(
    _user_id: str = Depends(get_authenticated_user_id),
    svc: MacroAlertsService = Depends(_macro_service),
):
    triggered = await svc.evaluate_rules()
    return {"status": "ok", "triggered_alert_ids": triggered, "count": len(triggered)}

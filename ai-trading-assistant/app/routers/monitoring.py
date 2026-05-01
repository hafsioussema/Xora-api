"""
Monitoring Router
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_database
from app.services.monitoring import MonitoringService

router = APIRouter(prefix="/monitoring", tags=["Monitoring"])


class ProductEventIngestRequest(BaseModel):
    event_name: str = Field(..., min_length=2)
    user_id: str | None = None
    session_id: str | None = None
    tab: str | None = None
    properties: dict = Field(default_factory=dict)


def _service(db: AsyncIOMotorDatabase = Depends(get_database)) -> MonitoringService:
    return MonitoringService(db)


@router.get("/health")
async def health_check(
    svc: MonitoringService = Depends(_service),
):
    """Service health / readiness check."""
    return await svc.health_check()


@router.get("/data-freshness")
async def data_freshness(
    svc: MonitoringService = Depends(_service),
):
    """Check when each collection was last updated."""
    return await svc.data_freshness()


@router.get("/stats")
async def collection_stats(
    svc: MonitoringService = Depends(_service),
):
    """Get document counts per collection."""
    return await svc.collection_stats()


@router.get("/llm/usage-summary")
async def llm_usage_summary(
    date_key: str | None = None,
    svc: MonitoringService = Depends(_service),
):
    """Admin dashboard summary for daily LLM usage/cost by user/tenant/workspace."""
    return await svc.llm_dashboard_summary(date_key=date_key)


@router.get("/llm/usage-ledger")
async def llm_usage_ledger(
    limit: int = 100,
    svc: MonitoringService = Depends(_service),
):
    """Recent raw LLM token/cost ledger entries."""
    return await svc.llm_recent_usage(limit=limit)


@router.post("/product/events")
async def ingest_product_event(
    body: ProductEventIngestRequest,
    svc: MonitoringService = Depends(_service),
):
    return await svc.ingest_product_event(body.model_dump(mode="json"))


@router.get("/product/funnel")
async def product_funnel(
    days: int = 30,
    svc: MonitoringService = Depends(_service),
):
    return await svc.product_funnel(days=days)


@router.get("/product/feature-adoption")
async def product_feature_adoption(
    days: int = 30,
    svc: MonitoringService = Depends(_service),
):
    return await svc.feature_adoption(days=days)


@router.get("/product/retention-cohorts")
async def product_retention_cohorts(
    days: int = 30,
    svc: MonitoringService = Depends(_service),
):
    return await svc.retention_cohorts(days=days)


@router.get("/slo/snapshot")
async def slo_snapshot(
    hours: int = 24,
    svc: MonitoringService = Depends(_service),
):
    return await svc.slo_snapshot(hours=hours)


@router.post("/drift/alerts/run")
async def run_drift_alerts(
    user_id: str,
    symbol: str,
    timeframe: str,
    svc: MonitoringService = Depends(_service),
):
    return await svc.run_drift_alerts(user_id=user_id, symbol=symbol, timeframe=timeframe)


@router.get("/ml/training-runs")
async def ml_training_runs(
    limit: int = 20,
    svc: MonitoringService = Depends(_service),
):
    return await svc.ml_training_runs(limit=limit)


@router.get("/ml/quality-alerts")
async def ml_quality_alerts(
    limit: int = 50,
    svc: MonitoringService = Depends(_service),
):
    return await svc.ml_quality_alerts(limit=limit)


@router.get("/ml/explainability-completeness")
async def ml_explainability_completeness(
    days: int = 30,
    svc: MonitoringService = Depends(_service),
):
    return await svc.ml_explainability_completeness(days=days)


@router.get("/compliance/pii-inventory")
async def compliance_pii_inventory(
    svc: MonitoringService = Depends(_service),
):
    return await svc.compliance_inventory()

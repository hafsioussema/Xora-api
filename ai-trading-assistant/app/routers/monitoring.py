"""
Monitoring Router
"""
from fastapi import APIRouter, Depends
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.dependencies import get_authenticated_user_id, get_database
from app.services.monitoring import MonitoringService

router = APIRouter(
    prefix="/api/v1/monitoring",
    tags=["Monitoring"],
    dependencies=[Depends(get_authenticated_user_id)],
)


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

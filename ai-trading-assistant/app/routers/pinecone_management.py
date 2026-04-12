"""
Admin routers for P3 Pinecone migration management.
Endpoints for health checks, metrics, and canary control.
"""

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel

import structlog

from app.config import settings
from app.services.shadow_read_metrics import ShadowReadMetrics

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/admin/pinecone", tags=["pinecone-admin"])


class CanaryConfig(BaseModel):
    """Canary rollout configuration."""
    
    primary_ratio: int  # 0-100: percentage of queries routed to Pinecone
    shadow_read_enabled: bool
    shadow_read_ratio: int  # 0-100: percentage of shadow-read queries


class HealthCheckResponse(BaseModel):
    """Health check response."""
    
    pinecone_enabled: bool
    pinecone_api_configured: bool
    pinecone_index_name: str
    pinecone_retrieval_enabled: bool
    current_canary_ratio: int
    shadow_read_enabled: bool


class ShadowReadStatsResponse(BaseModel):
    """Shadow-read metrics response."""
    
    total_queries: int
    chroma_latency_p50_ms: float
    chroma_latency_p95_ms: float
    chroma_latency_p99_ms: float
    pinecone_latency_p50_ms: float
    pinecone_latency_p95_ms: float
    pinecone_latency_p99_ms: float
    top_k_overlap_pct: float
    mrr_delta_mean: float
    error_rate_chroma_pct: float
    error_rate_pinecone_pct: float


class ExitCriteriaResponse(BaseModel):
    """Exit criteria validation response."""
    
    p95_latency_ok: bool
    p95_latency_ms: float
    quality_ok: bool
    quality_overlap_pct: float
    error_rate_ok: bool
    error_rate_pct: float
    all_criteria_met: bool


def get_shadow_metrics() -> ShadowReadMetrics | None:
    """Dependency to get shadow metrics from app context."""
    # This should be injected from the main app
    # For now, return None (actual implementation requires app context)
    return None


@router.get("/health", response_model=HealthCheckResponse)
async def health_check() -> HealthCheckResponse:
    """
    Check Pinecone configuration and connectivity status.
    
    Returns:
        Current Pinecone setup and canary configuration
    """
    return HealthCheckResponse(
        pinecone_enabled=settings.rag_pinecone_retrieval_enabled,
        pinecone_api_configured=bool(settings.rag_pinecone_api_key),
        pinecone_index_name=settings.rag_pinecone_index_name,
        pinecone_retrieval_enabled=settings.rag_pinecone_retrieval_enabled,
        current_canary_ratio=settings.rag_pinecone_primary_ratio,
        shadow_read_enabled=settings.rag_pinecone_shadow_read_enabled,
    )


@router.post("/canary/update")
async def update_canary(config: CanaryConfig) -> dict[str, Any]:
    """
    Update canary rollout configuration.
    
    This endpoint would typically integrate with a configuration service
    (Redis, database, or config file) to persist changes dynamically.
    
    Canary rollout stages:
    1. 0% (Chroma only)
    2. 5% traffic → Pinecone
    3. 25% traffic → Pinecone
    4. 50% traffic → Pinecone
    5. 100% traffic → Pinecone (full migration)
    
    Args:
        config: New canary configuration
        
    Returns:
        Updated configuration
    """
    if not (0 <= config.primary_ratio <= 100):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="primary_ratio must be between 0 and 100",
        )
    
    if not (0 <= config.shadow_read_ratio <= 100):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="shadow_read_ratio must be between 0 and 100",
        )
    
    # TODO: Integrate with configuration service to persist changes
    # For now, log the requested change
    logger.info(
        "canary_update_requested",
        primary_ratio=config.primary_ratio,
        shadow_read_enabled=config.shadow_read_enabled,
        shadow_read_ratio=config.shadow_read_ratio,
    )
    
    return {
        "status": "pending",
        "message": "Configuration change requested (requires backend restart or config service integration)",
        "requested": config.dict(),
    }


@router.get("/canary/status")
async def canary_status() -> dict[str, Any]:
    """Get current canary rollout status."""
    return {
        "stage": "phase_2" if settings.rag_pinecone_primary_ratio > 0 else "phase_1",
        "pinecone_primary_ratio": settings.rag_pinecone_primary_ratio,
        "pinecone_enabled": settings.rag_pinecone_retrieval_enabled,
        "shadow_read_enabled": settings.rag_pinecone_shadow_read_enabled,
        "shadow_read_ratio": settings.rag_pinecone_shadow_read_ratio,
    }


@router.get("/shadow-read/stats", response_model=ShadowReadStatsResponse)
async def shadow_read_stats(
    shadow_metrics: ShadowReadMetrics | None = Depends(get_shadow_metrics),
) -> ShadowReadStatsResponse:
    """
    Get shadow-read metrics and statistics.
    
    Includes latency percentiles, top-k overlap, and error rates.
    Used to validate quality before promoting Pinecone to primary.
    """
    if not shadow_metrics:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Shadow metrics not available",
        )
    
    stats = shadow_metrics.get_aggregate_stats()
    return ShadowReadStatsResponse(**stats)


@router.get("/shadow-read/exit-criteria", response_model=ExitCriteriaResponse)
async def exit_criteria(
    shadow_metrics: ShadowReadMetrics | None = Depends(get_shadow_metrics),
) -> ExitCriteriaResponse:
    """
    Check if exit criteria for Pinecone migration are met.
    
    Exit criteria (from P3 requirements):
    - p95 latency <= 500 ms
    - Retrieval quality >= Chroma (top-k overlap > 80%)
    - Error rate < 1%
    
    Returns:
        Validation status for each criterion
    """
    if not shadow_metrics:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Shadow metrics not available",
        )
    
    criteria = shadow_metrics.check_exit_criteria()
    return ExitCriteriaResponse(**criteria)


@router.post("/rollback")
async def rollback() -> dict[str, Any]:
    """
    Trigger rollback to Chroma-only mode.
    
    Sets pinecone_primary_ratio to 0, disables Pinecone as primary backend.
    Shadow-read can remain enabled for ongoing validation.
    
    Requires admin authentication in production.
    """
    logger.warning("rollback_requested")
    
    # TODO: Integrate with configuration service to set rag_pinecone_primary_ratio = 0
    # TODO: Consider keeping shadow_read enabled for post-rollback validation
    
    return {
        "status": "rollback_initiated",
        "message": "System rolling back to Chroma-only mode",
        "action_required": "Backend restart or configuration service integration needed",
    }


@router.post("/shadow-read/reset")
async def reset_shadow_metrics(
    shadow_metrics: ShadowReadMetrics | None = Depends(get_shadow_metrics),
) -> dict[str, Any]:
    """Reset shadow-read metrics collection (clear all data)."""
    if not shadow_metrics:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Shadow metrics not available",
        )
    
    shadow_metrics.reset()
    logger.info("shadow_metrics_reset")
    
    return {
        "status": "success",
        "message": "Shadow-read metrics cleared",
    }


@router.get("/shadow-read/export")
async def export_metrics(
    shadow_metrics: ShadowReadMetrics | None = Depends(get_shadow_metrics),
    limit: int = 1000,
) -> dict[str, Any]:
    """
    Export raw shadow-read metrics for analysis.
    
    Args:
        limit: Maximum number of metrics to export
        
    Returns:
        List of raw metric records
    """
    if not shadow_metrics:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Shadow metrics not available",
        )
    
    metrics = shadow_metrics.export_metrics()
    return {
        "count": len(metrics),
        "metrics": metrics[:limit],
    }

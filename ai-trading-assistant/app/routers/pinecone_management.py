"""
Admin router for Pinecone runtime configuration.
"""

from typing import Any

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

import structlog

from app.config import settings

logger = structlog.get_logger(__name__)

router = APIRouter(prefix="/api/admin/pinecone", tags=["pinecone-admin"])


class PineconeConfig(BaseModel):
    """Pinecone rollout configuration."""

    primary_ratio: int


class HealthCheckResponse(BaseModel):
    """Health check response."""

    pinecone_enabled: bool
    pinecone_api_configured: bool
    pinecone_index_name: str
    pinecone_retrieval_enabled: bool
    current_primary_ratio: int


@router.get("/health", response_model=HealthCheckResponse)
async def health_check() -> HealthCheckResponse:
    """Check Pinecone configuration status."""
    return HealthCheckResponse(
        pinecone_enabled=settings.rag_pinecone_retrieval_enabled,
        pinecone_api_configured=bool(settings.rag_pinecone_api_key),
        pinecone_index_name=settings.rag_pinecone_index_name,
        pinecone_retrieval_enabled=settings.rag_pinecone_retrieval_enabled,
        current_primary_ratio=settings.rag_pinecone_primary_ratio,
    )


@router.post("/ratio/update")
async def update_ratio(config: PineconeConfig) -> dict[str, Any]:
    """
    Update Pinecone routing ratio.

    Note: this endpoint currently logs intent; persistent dynamic config is not wired.
    """
    if not (0 <= config.primary_ratio <= 100):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="primary_ratio must be between 0 and 100",
        )

    logger.info("pinecone_ratio_update_requested", primary_ratio=config.primary_ratio)

    return {
        "status": "pending",
        "message": "Ratio update requested (requires restart or dynamic config backend)",
        "requested": config.dict(),
    }


@router.get("/status")
async def pinecone_status() -> dict[str, Any]:
    """Get current Pinecone rollout status."""
    return {
        "pinecone_primary_ratio": settings.rag_pinecone_primary_ratio,
        "pinecone_enabled": settings.rag_pinecone_retrieval_enabled,
    }

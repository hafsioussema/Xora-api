"""
Internal wallet analysis router.

Schedules wallet profile enrichment in the background after wallet connect.
This route is intentionally lightweight: it returns immediately and lets the
analyzer update MongoDB asynchronously.
"""
from __future__ import annotations

import asyncio
import structlog
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from motor.motor_asyncio import AsyncIOMotorDatabase
from pydantic import BaseModel, Field

from app.config import settings
from app.dependencies import get_database
from app.services.wallet_analyzer import WalletAnalyzer

logger = structlog.get_logger(__name__)
router = APIRouter(prefix="/api/v1/internal/wallet", tags=["Wallet Analysis"])

_background_tasks: set[asyncio.Task[Any]] = set()


class WalletAnalysisRequest(BaseModel):
    walletAddress: str = Field(..., min_length=3, description="Wallet address to analyze")
    force: bool = Field(default=False, description="Force re-analysis even if recent analysis exists")


def _schedule_task(coro: asyncio.Future[Any] | asyncio.Task[Any]) -> None:
    task = asyncio.create_task(coro)
    _background_tasks.add(task)

    def _cleanup(done_task: asyncio.Task[Any]) -> None:
        _background_tasks.discard(done_task)

    task.add_done_callback(_cleanup)


async def _run_analysis(db: AsyncIOMotorDatabase, wallet_address: str, force: bool) -> None:
    analyzer = WalletAnalyzer(db)
    result = await analyzer.analyze_and_update(wallet_address, force=force)
    logger.info("wallet_analysis_background_complete", extra={"wallet": wallet_address, "result": result})


@router.post("/analyze", status_code=202)
async def schedule_wallet_analysis(
    request: Request,
    payload: WalletAnalysisRequest,
    db: AsyncIOMotorDatabase = Depends(get_database),
):
    if db is None:
        raise HTTPException(status_code=503, detail="MongoDB is not connected")

    expected_token = settings.wallet_analysis_internal_token.strip()
    if expected_token:
        provided_token = request.headers.get("x-internal-token", "").strip()
        if provided_token != expected_token:
            raise HTTPException(status_code=401, detail="Invalid internal token")

    normalized = payload.walletAddress.lower().strip()
    _schedule_task(_run_analysis(db, normalized, payload.force))

    return {
        "scheduled": True,
        "walletAddress": normalized,
        "force": payload.force,
        "pendingTasks": len(_background_tasks),
    }
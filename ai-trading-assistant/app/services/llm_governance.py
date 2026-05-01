from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

import structlog
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings

logger = structlog.get_logger(__name__)


@dataclass
class LlmPreflightDecision:
    allowed: bool
    model: str
    throttle_level: str  # none | soft | hard
    reason: str | None = None


class LlmGovernanceService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.ledger = db.llm_usage_ledger
        self.daily_agg = db.llm_usage_daily_agg
        self.alerts = db.llm_quota_alerts

    @staticmethod
    def _date_key(ts: datetime) -> str:
        return ts.astimezone(timezone.utc).strftime("%Y-%m-%d")

    def estimate_cost_usd(self, prompt_tokens: int, completion_tokens: int) -> float:
        prompt_cost = (max(prompt_tokens, 0) / 1000.0) * settings.llm_cost_per_1k_prompt_tokens_usd
        completion_cost = (max(completion_tokens, 0) / 1000.0) * settings.llm_cost_per_1k_completion_tokens_usd
        return round(prompt_cost + completion_cost, 8)

    async def _daily_cost(self, scope_type: str, scope_id: str, date_key: str) -> float:
        row = await self.daily_agg.find_one(
            {"scope_type": scope_type, "scope_id": scope_id, "date_key": date_key},
            projection={"estimated_cost_usd": 1, "_id": 0},
        )
        return float((row or {}).get("estimated_cost_usd") or 0.0)

    async def preflight(
        self,
        *,
        user_id: str,
        tenant_id: str,
        workspace_id: str,
        requested_model: str,
    ) -> LlmPreflightDecision:
        now = datetime.now(timezone.utc)
        date_key = self._date_key(now)

        user_cost = await self._daily_cost("user", user_id, date_key)
        tenant_cost = await self._daily_cost("tenant", tenant_id, date_key)
        workspace_cost = await self._daily_cost("workspace", workspace_id, date_key)

        hard_hit = (
            user_cost >= settings.llm_hard_quota_user_daily_usd
            or tenant_cost >= settings.llm_hard_quota_tenant_daily_usd
            or workspace_cost >= settings.llm_hard_quota_workspace_daily_usd
        )
        if hard_hit:
            await self._emit_alert(
                scope_type="user",
                scope_id=user_id,
                date_key=date_key,
                severity="critical",
                message="Hard LLM quota reached; request blocked",
                metadata={
                    "user_cost": user_cost,
                    "tenant_cost": tenant_cost,
                    "workspace_cost": workspace_cost,
                },
            )
            return LlmPreflightDecision(
                allowed=False,
                model=requested_model,
                throttle_level="hard",
                reason="LLM hard quota reached",
            )

        soft_hit = (
            user_cost >= settings.llm_soft_quota_user_daily_usd
            or tenant_cost >= settings.llm_soft_quota_tenant_daily_usd
            or workspace_cost >= settings.llm_soft_quota_workspace_daily_usd
        )
        if soft_hit:
            fallback_model = settings.gemini_fallback_model or requested_model
            await self._emit_alert(
                scope_type="tenant",
                scope_id=tenant_id,
                date_key=date_key,
                severity="warning",
                message="Soft LLM quota reached; downgraded model",
                metadata={
                    "requested_model": requested_model,
                    "fallback_model": fallback_model,
                    "user_cost": user_cost,
                    "tenant_cost": tenant_cost,
                    "workspace_cost": workspace_cost,
                },
            )
            return LlmPreflightDecision(
                allowed=True,
                model=fallback_model,
                throttle_level="soft",
                reason="LLM soft quota reached; downgraded model",
            )

        return LlmPreflightDecision(allowed=True, model=requested_model, throttle_level="none")

    async def record_usage(
        self,
        *,
        user_id: str,
        tenant_id: str,
        workspace_id: str,
        model: str,
        operation: str,
        prompt_tokens: int,
        completion_tokens: int,
        total_tokens: int,
        latency_ms: int | None,
        status: str = "ok",
    ) -> None:
        now = datetime.now(timezone.utc)
        date_key = self._date_key(now)
        estimated_cost_usd = self.estimate_cost_usd(prompt_tokens, completion_tokens)

        await self.ledger.insert_one(
            {
                "timestamp": now,
                "date_key": date_key,
                "user_id": user_id,
                "tenant_id": tenant_id,
                "workspace_id": workspace_id,
                "model": model,
                "operation": operation,
                "prompt_tokens": int(prompt_tokens or 0),
                "completion_tokens": int(completion_tokens or 0),
                "total_tokens": int(total_tokens or 0),
                "estimated_cost_usd": estimated_cost_usd,
                "latency_ms": latency_ms,
                "status": status,
            }
        )

        for scope_type, scope_id in (("user", user_id), ("tenant", tenant_id), ("workspace", workspace_id)):
            await self.daily_agg.update_one(
                {"scope_type": scope_type, "scope_id": scope_id, "date_key": date_key},
                {
                    "$inc": {
                        "request_count": 1,
                        "prompt_tokens": int(prompt_tokens or 0),
                        "completion_tokens": int(completion_tokens or 0),
                        "total_tokens": int(total_tokens or 0),
                        "estimated_cost_usd": estimated_cost_usd,
                    },
                    "$set": {"updated_at": now},
                    "$setOnInsert": {
                        "scope_type": scope_type,
                        "scope_id": scope_id,
                        "date_key": date_key,
                        "created_at": now,
                    },
                },
                upsert=True,
            )

    async def _emit_alert(
        self,
        *,
        scope_type: str,
        scope_id: str,
        date_key: str,
        severity: str,
        message: str,
        metadata: dict[str, Any],
    ) -> None:
        logger.warning("llm_quota_alert", extra={"severity": severity, "scope_type": scope_type, "scope_id": scope_id, "message": message})
        await self.alerts.insert_one(
            {
                "timestamp": datetime.now(timezone.utc),
                "date_key": date_key,
                "scope_type": scope_type,
                "scope_id": scope_id,
                "severity": severity,
                "message": message,
                "metadata": metadata,
            }
        )

    async def dashboard_summary(self, date_key: str | None = None) -> dict[str, Any]:
        if not date_key:
            date_key = self._date_key(datetime.now(timezone.utc))
        rows = await self.daily_agg.find({"date_key": date_key}).to_list(length=500)
        by_scope = {"user": [], "tenant": [], "workspace": []}
        for row in rows:
            scope_type = row.get("scope_type")
            if scope_type in by_scope:
                by_scope[scope_type].append(
                    {
                        "scope_id": row.get("scope_id"),
                        "request_count": row.get("request_count", 0),
                        "total_tokens": row.get("total_tokens", 0),
                        "estimated_cost_usd": round(float(row.get("estimated_cost_usd", 0.0)), 6),
                    }
                )
        return {"date_key": date_key, "summary": by_scope}


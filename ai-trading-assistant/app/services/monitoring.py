"""
Monitoring Service
Exposes health checks, data freshness, and collection statistics.
"""
import structlog
from datetime import datetime, timezone, timedelta
from motor.motor_asyncio import AsyncIOMotorDatabase
from app.services.llm_governance import LlmGovernanceService
from app.services.product_analytics import ProductAnalyticsService
from app.services.compliance_guard import ComplianceGuardService

logger = structlog.get_logger(__name__)

# Collections to monitor and their acceptable staleness (seconds)
FRESHNESS_THRESHOLDS: dict[str, int] = {
    "market_data": 600,       # 10 minutes
    "onchain_metrics": 3600,  # 1 hour
    "sentiment_data": 1800,   # 30 minutes
    "features": 900,          # 15 minutes
    "predictions": 900,       # 15 minutes
}


class MonitoringService:
    """Health checks, data freshness, and system stats."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.llm_governance = LlmGovernanceService(db)
        self.product_analytics = ProductAnalyticsService(db)
        self.compliance_guard = ComplianceGuardService()

    async def health_check(self) -> dict:
        """Basic health / readiness check."""
        try:
            # Ping MongoDB
            await self.db.command("ping")
            mongo_ok = True
        except Exception:
            mongo_ok = False

        return {
            "status": "healthy" if mongo_ok else "degraded",
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "services": {
                "mongodb": "connected" if mongo_ok else "disconnected",
            },
        }

    async def data_freshness(self) -> dict:
        """Check when each critical collection was last updated."""
        now = datetime.now(timezone.utc)
        report: dict = {}

        for col_name, threshold_secs in FRESHNESS_THRESHOLDS.items():
            collection = self.db[col_name]
            latest = await collection.find_one(
                {}, sort=[("timestamp", -1)], projection={"timestamp": 1, "_id": 0}
            )
            if latest and "timestamp" in latest:
                ts: datetime = latest["timestamp"]
                age_secs = (now - ts.replace(tzinfo=timezone.utc)).total_seconds()
                report[col_name] = {
                    "last_update": ts.isoformat(),
                    "age_seconds": round(age_secs, 1),
                    "threshold_seconds": threshold_secs,
                    "stale": age_secs > threshold_secs,
                }
            else:
                report[col_name] = {
                    "last_update": None,
                    "age_seconds": None,
                    "threshold_seconds": threshold_secs,
                    "stale": True,
                }

        return report

    async def collection_stats(self) -> dict:
        """Return document counts and storage stats per collection."""
        all_collections = await self.db.list_collection_names()
        stats: dict = {}

        for col_name in sorted(all_collections):
            if col_name.startswith("system."):
                continue
            count = await self.db[col_name].count_documents({})
            stats[col_name] = {"document_count": count}

        return stats

    async def llm_dashboard_summary(self, date_key: str | None = None) -> dict:
        return await self.llm_governance.dashboard_summary(date_key=date_key)

    async def llm_recent_usage(self, limit: int = 100) -> dict:
        rows = await self.db.llm_usage_ledger.find(
            {},
            projection={"_id": 0},
            sort=[("timestamp", -1)],
            limit=max(1, min(limit, 500)),
        ).to_list(length=max(1, min(limit, 500)))
        return {"count": len(rows), "items": rows}

    async def ingest_product_event(self, event: dict) -> dict:
        await self.product_analytics.ingest_event(event)
        return {"status": "ok"}

    async def product_funnel(self, days: int = 30) -> dict:
        return await self.product_analytics.funnel(days=days)

    async def feature_adoption(self, days: int = 30) -> dict:
        return await self.product_analytics.feature_adoption(days=days)

    async def retention_cohorts(self, days: int = 30) -> dict:
        return await self.product_analytics.retention_cohorts(days=days)

    async def slo_snapshot(self, hours: int = 24) -> dict:
        window = datetime.now(timezone.utc)
        from_dt = window - timedelta(hours=max(1, int(hours)))
        traces = await self.db.request_traces.find(
            {"timestamp": {"$gte": from_dt}},
            projection={"_id": 0},
            sort=[("timestamp", -1)],
            limit=5000,
        ).to_list(length=5000)
        decision = [t for t in traces if str(t.get("route", "")).startswith("/api/v1/decisions/recommend")]
        chat = [t for t in traces if str(t.get("route", "")).startswith("/api/v1/chat/")]
        fallback = [t for t in traces if t.get("fallback_used")]
        timeout = [t for t in traces if t.get("timeout")]
        def _p95(rows: list[dict]) -> int:
            vals = sorted([int(r.get("duration_ms") or 0) for r in rows])
            if not vals:
                return 0
            idx = int(0.95 * (len(vals) - 1))
            return vals[idx]
        chat_fail_rate = (len([x for x in chat if int(x.get("status_code") or 0) >= 500]) / len(chat)) if chat else 0.0
        timeout_rate = (len(timeout) / len(traces)) if traces else 0.0
        fallback_rate = (len(fallback) / len(chat)) if chat else 0.0
        payload = {
            "window_hours": hours,
            "decision_latency_p95_ms": _p95(decision),
            "chat_failure_rate": round(chat_fail_rate, 4),
            "timeout_rate": round(timeout_rate, 4),
            "fallback_frequency": round(fallback_rate, 4),
            "total_traces": len(traces),
        }
        alerts = []
        if payload["decision_latency_p95_ms"] > 2500:
            alerts.append("Decision latency SLO breached (>2500ms p95)")
        if payload["chat_failure_rate"] > 0.03:
            alerts.append("Chat failure SLO breached (>3%)")
        if payload["timeout_rate"] > 0.05:
            alerts.append("Timeout rate SLO breached (>5%)")
        if payload["fallback_frequency"] > 0.25:
            alerts.append("Fallback frequency elevated (>25%)")
        if alerts:
            await self.db.slo_alerts.insert_one(
                {
                    "timestamp": datetime.now(timezone.utc),
                    "alert_type": "slo_breach",
                    "alerts": alerts,
                    "metrics": payload,
                }
            )
        return {"metrics": payload, "alerts": alerts}

    async def run_drift_alerts(self, user_id: str, symbol: str, timeframe: str) -> dict:
        from app.services.decision_engine import DecisionEngineService
        svc = DecisionEngineService(self.db)
        drift = await svc.get_confidence_drift_monitor(
            user_id=user_id,
            days=60,
            symbol=symbol,
            timeframe=timeframe,
            bins=10,
        )
        monitor = (drift or {}).get("monitor", {})
        detected = bool(monitor.get("drift_detected"))
        runbook = "https://internal.runbooks/trading-confidence-drift"
        if detected:
            await self.db.drift_calibration_alerts.insert_one(
                {
                    "timestamp": datetime.now(timezone.utc),
                    "user_id": user_id,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "monitor": monitor,
                    "runbook_url": runbook,
                    "actionable_steps": [
                        "Review confidence calibration bins and ECE delta",
                        "Run adaptive weight recalibration",
                        "Lower trade confidence threshold until drift stabilizes",
                    ],
                }
            )
        return {"status": "ok", "drift_detected": detected, "monitor": monitor, "runbook_url": runbook}

    async def ml_training_runs(self, limit: int = 20) -> dict:
        rows = await self.db.ml_training_runs.find(
            {},
            projection={"_id": 0},
            sort=[("timestamp", -1)],
            limit=max(1, min(limit, 100)),
        ).to_list(length=max(1, min(limit, 100)))
        return {"count": len(rows), "items": rows}

    async def ml_quality_alerts(self, limit: int = 50) -> dict:
        rows = await self.db.ml_quality_alerts.find(
            {},
            projection={"_id": 0},
            sort=[("timestamp", -1)],
            limit=max(1, min(limit, 200)),
        ).to_list(length=max(1, min(limit, 200)))
        return {"count": len(rows), "items": rows}

    async def ml_explainability_completeness(self, days: int = 30) -> dict:
        since = datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))
        total = await self.db.decision_history.count_documents({"created_at": {"$gte": since}})
        incomplete = await self.db.ml_quality_alerts.count_documents(
            {"alert_type": "explainability_incomplete", "timestamp": {"$gte": since}}
        )
        complete = max(0, total - incomplete)
        rate = (complete / total) if total > 0 else 1.0
        return {
            "window_days": days,
            "total_decisions": total,
            "complete": complete,
            "incomplete": incomplete,
            "completeness_rate": round(rate, 4),
        }

    async def compliance_inventory(self) -> dict:
        return self.compliance_guard.pii_inventory()

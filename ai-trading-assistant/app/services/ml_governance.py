from __future__ import annotations

from datetime import datetime, timezone
from uuid import uuid4

from app.config import settings


class MLGovernanceService:
    def __init__(self, db):
        self.db = db

    async def persist_training_audit(
        self,
        *,
        symbol: str,
        timeframe: str,
        model_types: list[str],
        lookback: int,
        threshold: float,
        feature_docs: list[dict],
        training_results: list[dict],
    ) -> str:
        run_id = f"mlrun_{uuid4().hex[:12]}"
        now = datetime.now(timezone.utc)
        snapshot_limit = max(1, int(settings.ml_dataset_snapshot_max_rows))
        feature_snapshot = feature_docs[:snapshot_limit]

        await self.db["ml_training_runs"].insert_one(
            {
                "run_id": run_id,
                "timestamp": now,
                "symbol": symbol,
                "timeframe": timeframe,
                "model_types": model_types,
                "lookback": lookback,
                "threshold": threshold,
                "rows_total": len(feature_docs),
                "rows_snapshotted": len(feature_snapshot),
                "results": training_results,
            }
        )
        await self.db["ml_dataset_snapshots"].insert_one(
            {
                "run_id": run_id,
                "timestamp": now,
                "symbol": symbol,
                "timeframe": timeframe,
                "rows": feature_snapshot,
            }
        )
        return run_id

    async def evaluate_offline_online_degradation(self, *, symbol: str, timeframe: str, limit: int | None = None) -> dict:
        eval_limit = int(limit or settings.ml_offline_online_eval_window)
        active_versions = await self.db["model_versions"].find(
            {"symbol": symbol, "timeframe": timeframe, "is_active": True},
            {"version_id": 1, "accuracy": 1},
        ).to_list(length=20)
        offline_accuracy = max([float(v.get("accuracy") or 0.0) for v in active_versions], default=0.0)

        preds = await self.db["predictions"].find(
            {"symbol": symbol, "timeframe": timeframe, "evaluated": True},
            {"is_correct": 1},
        ).sort("timestamp", -1).limit(eval_limit).to_list(length=eval_limit)
        if preds:
            online_accuracy = sum(1 for p in preds if p.get("is_correct")) / len(preds)
        else:
            online_accuracy = 0.0

        gap = round(float(offline_accuracy) - float(online_accuracy), 4)
        degraded = gap >= float(settings.ml_offline_online_degradation_threshold)
        if degraded:
            await self.db["ml_quality_alerts"].insert_one(
                {
                    "timestamp": datetime.now(timezone.utc),
                    "alert_type": "offline_online_degradation",
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "offline_accuracy": round(float(offline_accuracy), 4),
                    "online_accuracy": round(float(online_accuracy), 4),
                    "gap": gap,
                    "threshold": float(settings.ml_offline_online_degradation_threshold),
                }
            )
        return {
            "symbol": symbol,
            "timeframe": timeframe,
            "offline_accuracy": round(float(offline_accuracy), 4),
            "online_accuracy": round(float(online_accuracy), 4),
            "gap": gap,
            "degraded": degraded,
        }

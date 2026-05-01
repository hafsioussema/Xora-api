from collections import defaultdict
from datetime import datetime, timezone, timedelta
import structlog

from app.models.decisions import DecisionOutcomeUpdateRequest
from app.config import settings

logger = structlog.get_logger(__name__)


class DecisionAutoResolutionMixin:
    """Handles updating outcomes of decision signals manually and automatically."""

    async def auto_resolve_pending_outcomes(
        self,
        user_id: str,
        lookback_hours: int = 72,
        limit: int = 300,
        trigger: str = "manual",
    ) -> dict:
        now = datetime.now(timezone.utc)
        since = now - timedelta(hours=max(1, int(lookback_hours)))
        query = {
            "user_id": user_id,
            "outcome": "pending",
            "created_at": {"$gte": since},
            "recommendation.action": {"$in": ["buy", "sell"]},
        }

        rows = await self.history_repo.find_many(query, sort=[("created_at", -1)], limit=max(1, int(limit)))
        resolved = 0
        skipped = 0
        checked = len(rows)
        skipped_reasons: dict[str, int] = defaultdict(int)
        max_candle_age_minutes = max(1, int(settings.decision_outcome_auto_resolve_max_candle_age_minutes))
        max_candle_age = timedelta(minutes=max_candle_age_minutes)

        for row in rows:
            rec = row.get("recommendation") or {}
            symbol = str(rec.get("symbol") or "")
            timeframe = str(rec.get("timeframe") or "1h")
            action = str(rec.get("action") or "wait")
            decision_id = str(rec.get("signal_id") or "")
            stop_loss = self._safe_float(rec.get("stop_loss"))
            take_profit = self._safe_float(rec.get("take_profit"))

            if not symbol or action not in {"buy", "sell"}:
                skipped += 1
                skipped_reasons["invalid_signal_context"] += 1
                continue
            if stop_loss is None and take_profit is None:
                skipped += 1
                skipped_reasons["missing_stops"] += 1
                continue

            candle = await self.market_repo.get_latest(symbol=symbol, timeframe=timeframe)
            if not candle:
                skipped += 1
                skipped_reasons["market_data_missing"] += 1
                continue

            high, low, close = self._extract_candle_ohlc(candle)
            if close is None:
                skipped += 1
                skipped_reasons["market_data_incomplete"] += 1
                continue

            raw_ts = candle.get("timestamp") if isinstance(candle, dict) else None
            candle_ts: datetime | None = None
            if isinstance(raw_ts, (int, float)):
                try:
                    ts_value = float(raw_ts)
                    if ts_value > 10_000_000_000:
                        ts_value = ts_value / 1000.0
                    candle_ts = datetime.fromtimestamp(ts_value, tz=timezone.utc)
                except Exception:
                    candle_ts = None
            elif isinstance(raw_ts, str) or isinstance(raw_ts, datetime):
                candle_ts = self._to_utc(raw_ts)

            if candle_ts and (now - candle_ts) > max_candle_age:
                skipped += 1
                skipped_reasons["market_data_stale"] += 1
                continue

            outcome = None
            reason = None
            if action == "buy":
                if stop_loss is not None and low is not None and low <= stop_loss:
                    outcome = "loss"
                    reason = "stop_loss_hit"
                elif take_profit is not None and high is not None and high >= take_profit:
                    outcome = "profit"
                    reason = "take_profit_hit"
            elif action == "sell":
                if stop_loss is not None and high is not None and high >= stop_loss:
                    outcome = "loss"
                    reason = "stop_loss_hit"
                elif take_profit is not None and low is not None and low <= take_profit:
                    outcome = "profit"
                    reason = "take_profit_hit"

            if not outcome:
                skipped += 1
                skipped_reasons["target_not_hit"] += 1
                continue

            await self.history_repo.update_outcome(
                signal_id=decision_id,
                user_id=user_id,
                outcome=outcome,
                user_action="accepted",
            )
            await self.db["decision_history"].update_one(
                {
                    "user_id": user_id,
                    "recommendation.signal_id": decision_id,
                },
                {
                    "$set": {
                        "auto_resolution": {
                            "trigger": trigger,
                            "resolved_at": datetime.now(timezone.utc),
                            "reason": reason,
                            "price_context": {
                                "high": high,
                                "low": low,
                                "close": close,
                                "symbol": symbol,
                                "timeframe": timeframe,
                            },
                        }
                    }
                },
            )
            resolved += 1

        run_summary = {
            "type": "auto_outcome_resolution",
            "user_id": user_id,
            "trigger": trigger,
            "checked": checked,
            "resolved": resolved,
            "skipped": skipped,
            "skipped_reasons": dict(skipped_reasons),
            "max_candle_age_minutes": max_candle_age_minutes,
            "lookback_hours": int(lookback_hours),
            "created_at": datetime.now(timezone.utc),
        }
        await self.db["decision_operations_metrics"].insert_one(run_summary)

        if resolved > 0:
            await self._publish_realtime_event(
                user_id=user_id,
                event_type="decision_auto_outcomes_resolved",
                payload={"summary": run_summary},
            )

        return {
            "status": "ok",
            "summary": run_summary,
        }

    async def record_outcome(
        self,
        user_id: str,
        decision_id: str,
        payload: DecisionOutcomeUpdateRequest,
    ) -> dict:
        existing = await self.history_repo.get_by_signal_id(decision_id, user_id=user_id)
        if not existing:
            return {
                "status": "not_found",
                "decision_id": decision_id,
            }

        modified = await self.history_repo.update_outcome(
            signal_id=decision_id,
            user_id=user_id,
            outcome=payload.outcome,
            user_action=payload.user_action,
        )

        rec = existing.get("recommendation") or {}
        recalibration = await self.recalibrate_adaptive_weights(
            user_id=user_id,
            symbol=rec.get("symbol"),
            timeframe=rec.get("timeframe"),
            lookback_days=30,
            trigger="outcome_update",
        )

        return {
            "status": "updated" if modified else "unchanged",
            "decision_id": decision_id,
            "outcome": payload.outcome,
            "user_action": payload.user_action,
            "recalibration": {
                "status": recalibration.get("status"),
                "updated_profiles": recalibration.get("updated_profiles", 0),
            },
        }

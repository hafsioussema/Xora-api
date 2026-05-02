import asyncio
import structlog
from collections import defaultdict
from datetime import datetime, timezone, timedelta

logger = structlog.get_logger(__name__)

_RECALIBRATION_LOCKS: dict[str, asyncio.Lock] = {}
_RECALIBRATION_LOCKS_GUARD = asyncio.Lock()


class DecisionRecalibrationMixin:
    """Handles adaptive weight recalibration and profile extraction."""

    async def _get_adaptive_profile(self, user_id: str, symbol: str, timeframe: str) -> dict:
        defaults = {
            "prediction_weight": self.config.default_prediction_weight,
            "risk_weight": self.config.default_risk_weight,
            "buy_sell_confidence_threshold": self.config.default_buy_sell_confidence_threshold,
            "wait_confidence_threshold": self.config.default_wait_confidence_threshold,
            "position_size_multiplier": self.config.default_position_size_multiplier,
            "per_action_multiplier": {
                "buy": self.config.default_per_action_multiplier,
                "sell": self.config.default_per_action_multiplier,
                "wait": self.config.default_per_action_multiplier,
            },
            "sample_size_closed": 0,
            "updated_at": datetime.now(timezone.utc),
        }
        doc = await self.db["decision_adaptive_weights"].find_one(
            {
                "user_id": user_id,
                "symbol": symbol,
                "timeframe": timeframe,
            },
            {"_id": 0},
        )
        if not doc:
            return defaults
        return {
            **defaults,
            **doc,
            "per_action_multiplier": {
                **defaults["per_action_multiplier"],
                **(doc.get("per_action_multiplier") or {}),
            },
        }

    async def _continuous_recalibration_if_needed(self, user_id: str, symbol: str, timeframe: str) -> None:
        profile = await self._get_adaptive_profile(user_id=user_id, symbol=symbol, timeframe=timeframe)
        updated_at = self._to_utc(profile.get("updated_at"))
        sample_size = int(profile.get("sample_size_closed", 0) or 0)
        stale = updated_at is None or (datetime.now(timezone.utc) - updated_at) >= timedelta(hours=self.config.recalibration_stale_hours)
        if sample_size >= self.config.recalibration_min_closed_samples and stale:
            await self.recalibrate_adaptive_weights(
                user_id=user_id,
                symbol=symbol,
                timeframe=timeframe,
                lookback_days=30,
                trigger="continuous",
            )

    async def _get_recalibration_lock(self, key: str) -> asyncio.Lock:
        async with _RECALIBRATION_LOCKS_GUARD:
            lock = _RECALIBRATION_LOCKS.get(key)
            if lock is None:
                lock = asyncio.Lock()
                _RECALIBRATION_LOCKS[key] = lock
            return lock

    async def recalibrate_adaptive_weights(
        self,
        user_id: str,
        symbol: str | None = None,
        timeframe: str | None = None,
        lookback_days: int = 30,
        trigger: str = "manual",
    ) -> dict:
        lock_key = f"{user_id}|{symbol or '*'}|{timeframe or '*'}"
        lock = await self._get_recalibration_lock(lock_key)
        async with lock:
            now = datetime.now(timezone.utc)
            since = now - timedelta(days=max(1, int(lookback_days)))

            query: dict = {
                "user_id": user_id,
                "created_at": {"$gte": since},
                "outcome": {"$in": ["profit", "loss", "neutral"]},
            }
            if symbol:
                query["recommendation.symbol"] = symbol
            if timeframe:
                query["recommendation.timeframe"] = timeframe

            rows = await self.history_repo.find_many(query, sort=[("created_at", -1)], limit=1200)
            if not rows:
                return {
                    "status": "insufficient_data",
                    "message": "No closed outcomes found for recalibration window",
                    "sample_size_closed": 0,
                }

            groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
            for row in rows:
                rec = row.get("recommendation") or {}
                sym = str(rec.get("symbol") or "UNKNOWN/USDT")
                tf = str(rec.get("timeframe") or "1h")
                groups[(sym, tf)].append(row)

            updated_profiles: list[dict] = []
            for (sym, tf), group_rows in groups.items():
                closed_count = len(group_rows)
                if closed_count < self.config.recalibration_min_group_samples:
                    continue

                wins = 0
                confidence_sum = 0.0
                action_rows: dict[str, list[dict]] = defaultdict(list)
                for row in group_rows:
                    outcome = str(row.get("outcome") or "pending")
                    rec = row.get("recommendation") or {}
                    conf = float(rec.get("confidence", 0.0) or 0.0)
                    action = str(rec.get("action") or "wait")
                    if outcome == "profit":
                        wins += 1
                    confidence_sum += conf
                    action_rows[action].append(row)

                global_win_rate = wins / closed_count
                avg_conf = confidence_sum / closed_count if closed_count > 0 else 0.0
                calibration_gap = abs(avg_conf - global_win_rate)

                prediction_weight = self._clamp(
                    self.config.formula_base_prediction_weight
                    - (calibration_gap * self.config.formula_prediction_gap_coeff)
                    + ((global_win_rate - self.config.formula_win_rate_center) * self.config.formula_prediction_wr_coeff),
                    self.config.formula_prediction_weight_min,
                    self.config.formula_prediction_weight_max,
                )
                risk_weight = round(1.0 - prediction_weight, 4)

                threshold = self._clamp(
                    self.config.formula_threshold_base
                    + ((self.config.formula_win_rate_center - global_win_rate) * self.config.formula_threshold_wr_coeff)
                    + (calibration_gap * self.config.formula_threshold_gap_coeff),
                    self.config.formula_threshold_min,
                    self.config.formula_threshold_max,
                )
                wait_threshold = self._clamp(
                    threshold - self.config.formula_wait_threshold_delta,
                    self.config.formula_wait_threshold_floor,
                    threshold,
                )

                size_multiplier = self._clamp(
                    self.config.formula_size_base + (global_win_rate * self.config.formula_size_wr_coeff),
                    self.config.formula_size_min,
                    self.config.formula_size_max,
                )

                per_action_multiplier: dict[str, float] = {
                    "buy": self.config.default_per_action_multiplier,
                    "sell": self.config.default_per_action_multiplier,
                    "wait": self.config.default_per_action_multiplier,
                }
                for action, action_group in action_rows.items():
                    if action not in per_action_multiplier or not action_group:
                        continue
                    action_wins = sum(1 for row in action_group if str(row.get("outcome") or "") == "profit")
                    action_wr = action_wins / len(action_group)
                    ratio = (action_wr / global_win_rate) if global_win_rate > 0 else 1.0
                    per_action_multiplier[action] = round(
                        self._clamp(ratio, self.config.per_action_multiplier_min, self.config.per_action_multiplier_max),
                        4,
                    )

                profile = {
                    "user_id": user_id,
                    "symbol": sym,
                    "timeframe": tf,
                    "prediction_weight": round(prediction_weight, 4),
                    "risk_weight": risk_weight,
                    "buy_sell_confidence_threshold": round(threshold, 4),
                    "wait_confidence_threshold": round(wait_threshold, 4),
                    "position_size_multiplier": round(size_multiplier, 4),
                    "per_action_multiplier": per_action_multiplier,
                    "calibration_gap": round(calibration_gap, 4),
                    "sample_size_closed": closed_count,
                    "global_win_rate_closed": round(global_win_rate, 4),
                    "trigger": trigger,
                    "lookback_days": max(1, int(lookback_days)),
                    "updated_at": now,
                }
                await self.db["decision_adaptive_weights"].update_one(
                    {
                        "user_id": user_id,
                        "symbol": sym,
                        "timeframe": tf,
                    },
                    {"$set": profile},
                    upsert=True,
                )
                updated_profiles.append(profile)

            return {
                "status": "ok",
                "updated_profiles": len(updated_profiles),
                "items": updated_profiles,
                "trigger": trigger,
                "lookback_days": max(1, int(lookback_days)),
            }

    async def get_adaptive_weights(self, user_id: str, symbol: str, timeframe: str) -> dict:
        profile = await self._get_adaptive_profile(user_id=user_id, symbol=symbol, timeframe=timeframe)
        return {
            "status": "ok",
            "weights": profile,
        }

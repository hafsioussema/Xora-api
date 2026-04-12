"""Custom alerts service: create/list rules and evaluate trigger conditions."""
from __future__ import annotations

from datetime import datetime, timezone
from statistics import fmean
from uuid import uuid4

from app.repositories.alerts_repo import AlertsRepository
from app.repositories.custom_alert_rules_repo import CustomAlertRulesRepository
from app.repositories.market_data_repo import MarketDataRepository


class CustomAlertsService:
    def __init__(self, db):
        self.db = db
        self.rules_repo = CustomAlertRulesRepository(db)
        self.alerts_repo = AlertsRepository(db)
        self.market_repo = MarketDataRepository(db)

    async def create_rule(
        self,
        *,
        user_id: str,
        name: str,
        symbol: str,
        timeframe: str,
        rule_type: str,
        condition: dict,
        severity: str = "medium",
    ) -> dict:
        now = datetime.now(timezone.utc)
        rule_id = f"car_{now.strftime('%Y%m%d%H%M%S')}_{uuid4().hex[:6]}"
        doc = {
            "rule_id": rule_id,
            "user_id": user_id,
            "name": name,
            "symbol": symbol.upper(),
            "timeframe": timeframe,
            "rule_type": rule_type,
            "condition": condition,
            "severity": severity,
            "is_active": True,
            "state": {},
            "trigger_count": 0,
            "last_triggered_at": None,
            "created_at": now,
            "updated_at": now,
        }
        await self.rules_repo.create_rule(doc)
        return {k: v for k, v in doc.items() if k != "_id"}

    async def list_rules(self, user_id: str, active_only: bool = True, limit: int = 100) -> list[dict]:
        return await self.rules_repo.list_rules(user_id=user_id, active_only=active_only, limit=limit)

    async def list_user_alerts(self, user_id: str, limit: int = 100, acknowledged: bool | None = None) -> list[dict]:
        query = {"user_id": user_id}
        if acknowledged is not None:
            query["acknowledged"] = acknowledged
        return await self.alerts_repo.find_many(query, sort=[("created_at", -1)], limit=limit)

    async def acknowledge_user_alert(self, user_id: str, alert_id: str) -> int:
        result = await self.alerts_repo.collection.update_one(
            {"user_id": user_id, "alert_id": alert_id},
            {"$set": {"acknowledged": True, "acknowledged_at": datetime.now(timezone.utc)}},
        )
        return result.modified_count

    async def evaluate_symbol(self, symbol: str, timeframe: str) -> list[str]:
        rules = await self.rules_repo.list_for_symbol(symbol=symbol.upper(), timeframe=timeframe, active_only=True)
        if not rules:
            return []

        candles = await self.market_repo.get_candles(symbol=symbol.upper(), timeframe=timeframe, limit=250)
        if not candles:
            return []

        candles = list(reversed(candles))
        closes = [float(c.get("close", 0) or 0) for c in candles]
        current_price = closes[-1]
        previous_price = closes[-2] if len(closes) >= 2 else current_price

        triggered_ids: list[str] = []
        now = datetime.now(timezone.utc)

        for rule in rules:
            rule_type = str(rule.get("rule_type") or "")
            state = rule.get("state") or {}
            condition = rule.get("condition") or {}
            should_trigger = False
            trigger_message = ""
            next_state = dict(state)

            if rule_type == "price_threshold":
                threshold = float(condition.get("threshold", 0) or 0)
                direction = str(condition.get("direction") or "above")
                if direction == "above":
                    should_trigger = previous_price <= threshold < current_price
                else:
                    should_trigger = previous_price >= threshold > current_price
                trigger_message = (
                    f"Price {direction} threshold for {symbol.upper()}: "
                    f"{previous_price:.6f} -> {current_price:.6f} (threshold {threshold:.6f})"
                )
                next_state = {"last_price": current_price}

            elif rule_type == "ma_crossover":
                fast_period = int(condition.get("fast_period", 9) or 9)
                slow_period = int(condition.get("slow_period", 21) or 21)
                direction = str(condition.get("direction") or "bullish")
                need = max(fast_period, slow_period) + 1
                if len(closes) >= need:
                    prev_fast = fmean(closes[-(fast_period + 1):-1])
                    prev_slow = fmean(closes[-(slow_period + 1):-1])
                    curr_fast = fmean(closes[-fast_period:])
                    curr_slow = fmean(closes[-slow_period:])
                    if direction == "bullish":
                        should_trigger = prev_fast <= prev_slow and curr_fast > curr_slow
                    else:
                        should_trigger = prev_fast >= prev_slow and curr_fast < curr_slow
                    trigger_message = (
                        f"MA crossover {direction} for {symbol.upper()} ({timeframe}): "
                        f"fast={curr_fast:.6f}, slow={curr_slow:.6f}"
                    )
                    next_state = {
                        "prev_fast": prev_fast,
                        "prev_slow": prev_slow,
                        "curr_fast": curr_fast,
                        "curr_slow": curr_slow,
                    }

            if should_trigger:
                alert_id = f"alt_custom_{now.strftime('%Y%m%d%H%M%S')}_{uuid4().hex[:6]}"
                alert_doc = {
                    "alert_id": alert_id,
                    "user_id": rule.get("user_id"),
                    "rule_id": rule.get("rule_id"),
                    "type": "custom",
                    "severity": rule.get("severity", "medium"),
                    "symbol": symbol.upper(),
                    "message": trigger_message or f"Custom alert triggered for {symbol.upper()}",
                    "metadata": {
                        "rule_name": rule.get("name"),
                        "rule_type": rule_type,
                        "condition": condition,
                        "timeframe": timeframe,
                        "price": current_price,
                    },
                    "acknowledged": False,
                    "timestamp": now,
                    "created_at": now,
                }
                await self.alerts_repo.create_alert(alert_doc)
                await self.rules_repo.acknowledge_trigger(rule_id=rule.get("rule_id"), at=now)
                triggered_ids.append(alert_id)

            await self.rules_repo.update_state(rule_id=rule.get("rule_id"), state=next_state)

        return triggered_ids

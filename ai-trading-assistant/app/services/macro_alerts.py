"""Macro alert service.

Handles rule creation and trigger evaluation against ingested economic events.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.repositories.alerts_repo import AlertsRepository
from app.repositories.macro_alert_rules_repo import MacroAlertRulesRepository
from app.repositories.macro_events_repo import MacroEventsRepository

_IMPACT_LEVEL = {"low": 1, "medium": 2, "high": 3}


class MacroAlertsService:
    def __init__(self, db):
        self.rules_repo = MacroAlertRulesRepository(db)
        self.events_repo = MacroEventsRepository(db)
        self.alerts_repo = AlertsRepository(db)

    async def create_rule(
        self,
        *,
        user_id: str,
        name: str,
        countries: list[str],
        min_impact: str,
        keywords: list[str],
        minutes_before: int,
        severity: str,
    ) -> dict:
        now = datetime.now(timezone.utc)
        rule_id = f"mar_{now.strftime('%Y%m%d%H%M%S')}_{uuid4().hex[:6]}"
        doc = {
            "rule_id": rule_id,
            "user_id": user_id,
            "name": name,
            "countries": [c.upper() for c in countries],
            "min_impact": (min_impact or "medium").lower(),
            "keywords": [k.lower().strip() for k in keywords if str(k).strip()],
            "minutes_before": max(0, int(minutes_before)),
            "severity": severity,
            "is_active": True,
            "state": {"alerted_event_ids": []},
            "trigger_count": 0,
            "created_at": now,
            "updated_at": now,
        }
        await self.rules_repo.create_rule(doc)
        return {k: v for k, v in doc.items() if k != "_id"}

    async def list_rules(self, user_id: str, active_only: bool = True, limit: int = 100) -> list[dict]:
        return await self.rules_repo.list_rules(user_id=user_id, active_only=active_only, limit=limit)

    async def evaluate_rules(self) -> list[str]:
        now = datetime.now(timezone.utc)
        horizon = now + timedelta(hours=24)
        events = await self.events_repo.list_upcoming(start=now, end=horizon, limit=400)
        if not events:
            return []

        rules = await self.rules_repo.list_all_active(limit=500)
        if not rules:
            return []

        created_alert_ids: list[str] = []

        for rule in rules:
            state = rule.get("state") or {}
            alerted = set(state.get("alerted_event_ids") or [])

            for event in events:
                if not self._event_matches_rule(event, rule):
                    continue

                event_id = str(event.get("event_id") or "")
                if not event_id or event_id in alerted:
                    continue

                event_time = event.get("timestamp")
                if not isinstance(event_time, datetime):
                    continue
                if event_time.tzinfo is None:
                    event_time = event_time.replace(tzinfo=timezone.utc)

                minutes_before = int(rule.get("minutes_before", 0) or 0)
                trigger_at = event_time - timedelta(minutes=minutes_before)
                # Trigger in a stable window to avoid missing an event if scheduler is late.
                if not (trigger_at <= now <= event_time + timedelta(minutes=5)):
                    continue

                alert_id = await self._create_macro_alert(rule=rule, event=event)
                created_alert_ids.append(alert_id)
                alerted.add(event_id)

            await self.rules_repo.update_state(rule_id=rule.get("rule_id"), state={"alerted_event_ids": list(alerted)})

        return created_alert_ids

    async def _create_macro_alert(self, *, rule: dict, event: dict) -> str:
        now = datetime.now(timezone.utc)
        alert_id = f"alt_macro_{now.strftime('%Y%m%d%H%M%S')}_{uuid4().hex[:6]}"
        event_time = event.get("timestamp")
        if isinstance(event_time, datetime):
            event_iso = event_time.isoformat()
        else:
            event_iso = str(event_time)

        message = (
            f"Macro event alert: {event.get('title')} ({event.get('country')}, impact={event.get('impact')}) "
            f"scheduled at {event_iso}"
        )
        doc = {
            "alert_id": alert_id,
            "user_id": rule.get("user_id"),
            "rule_id": rule.get("rule_id"),
            "type": "macro_event",
            "severity": rule.get("severity", "medium"),
            "symbol": "GLOBAL",
            "message": message,
            "metadata": {
                "rule_name": rule.get("name"),
                "event_id": event.get("event_id"),
                "event_title": event.get("title"),
                "country": event.get("country"),
                "impact": event.get("impact"),
                "event_time": event_iso,
                "minutes_before": rule.get("minutes_before"),
            },
            "acknowledged": False,
            "timestamp": now,
            "created_at": now,
        }
        await self.alerts_repo.create_alert(doc)
        return alert_id

    @staticmethod
    def _event_matches_rule(event: dict, rule: dict) -> bool:
        event_country = str(event.get("country") or "GLOBAL").upper()
        event_impact = str(event.get("impact") or "medium").lower()
        event_title = str(event.get("title") or "").lower()

        countries = [str(c).upper() for c in (rule.get("countries") or [])]
        if countries and event_country not in countries:
            return False

        min_impact = str(rule.get("min_impact") or "medium").lower()
        if _IMPACT_LEVEL.get(event_impact, 1) < _IMPACT_LEVEL.get(min_impact, 2):
            return False

        keywords = [str(k).lower() for k in (rule.get("keywords") or []) if str(k).strip()]
        if keywords and not any(k in event_title for k in keywords):
            return False

        return True

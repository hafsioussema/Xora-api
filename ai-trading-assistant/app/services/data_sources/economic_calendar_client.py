"""Economic calendar client.

Fetches upcoming macro events from free public economic calendar feeds.
"""
from __future__ import annotations

import hashlib
import structlog
from datetime import datetime, timezone

import httpx

logger = structlog.get_logger(__name__)

CALENDAR_SOURCES = [
    "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
]


def _parse_event_time(raw: str | None) -> datetime | None:
    if not raw:
        return None
    candidate = str(raw).strip()
    try:
        if candidate.endswith("Z"):
            return datetime.fromisoformat(candidate.replace("Z", "+00:00"))
        parsed = datetime.fromisoformat(candidate)
        if parsed.tzinfo is None:
            return parsed.replace(tzinfo=timezone.utc)
        return parsed.astimezone(timezone.utc)
    except Exception as _exc:
        logger.debug("Silenced exception", exc_info=True)
        return None


class EconomicCalendarClient:
    def __init__(self):
        self.client = httpx.AsyncClient(timeout=12.0)

    async def fetch_upcoming_events(self) -> list[dict]:
        events: list[dict] = []
        now = datetime.now(timezone.utc)

        for url in CALENDAR_SOURCES:
            try:
                response = await self.client.get(url)
                response.raise_for_status()
                payload = response.json()
                if not isinstance(payload, list):
                    continue

                for row in payload:
                    if not isinstance(row, dict):
                        continue

                    title = str(row.get("title") or row.get("event") or "").strip()
                    country = str(row.get("country") or row.get("currency") or "GLOBAL").upper().strip()
                    impact = str(row.get("impact") or row.get("impact_label") or "medium").lower().strip()
                    event_time = _parse_event_time(row.get("date") or row.get("timestamp") or row.get("time"))
                    if not title or event_time is None:
                        continue

                    if event_time < now:
                        continue

                    if impact not in {"low", "medium", "high"}:
                        impact = "medium"

                    event_key = f"{event_time.isoformat()}|{country}|{title}|{impact}"
                    event_id = hashlib.sha1(event_key.encode("utf-8")).hexdigest()[:20]

                    events.append(
                        {
                            "event_id": f"eco_{event_id}",
                            "timestamp": event_time,
                            "title": title,
                            "country": country,
                            "impact": impact,
                            "actual": row.get("actual"),
                            "forecast": row.get("forecast"),
                            "previous": row.get("previous"),
                            "source": "fair_economy",
                            "raw": row,
                        }
                    )
            except Exception as exc:
                logger.warning("Economic calendar fetch failed for %s: %s", url, exc)

        # Deduplicate by event_id and return chronological order.
        dedup: dict[str, dict] = {event["event_id"]: event for event in events}
        return sorted(dedup.values(), key=lambda item: item["timestamp"])

    async def close(self):
        await self.client.aclose()

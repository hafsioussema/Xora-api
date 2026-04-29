import structlog
import asyncio
import smtplib
from email.message import EmailMessage
from datetime import datetime, timezone, timedelta
from collections import defaultdict

import httpx

from app.models.decisions import ConfidenceAlertItem, ConfidenceAlertPreferences
from app.config import settings

logger = structlog.get_logger(__name__)


class DecisionAlertDeliveryMixin:
    """Handles alert preferences, SMTP/Webhook generation, and operations metrics."""

    async def get_confidence_alert_preferences(self, user_id: str) -> dict:
        defaults = ConfidenceAlertPreferences().model_dump(mode="json")
        row = await self.db["decision_alert_preferences"].find_one({"user_id": user_id}, {"_id": 0})
        if not row:
            return {
                "status": "ok",
                "preferences": defaults,
            }

        prefs = {
            **defaults,
            "enabled": bool(row.get("enabled", defaults["enabled"])),
            "threshold": float(row.get("threshold", defaults["threshold"])),
            "comparator": str(row.get("comparator", defaults["comparator"])),
            "include_wait": bool(row.get("include_wait", defaults["include_wait"])),
            "symbol": row.get("symbol"),
            "timeframe": row.get("timeframe"),
            "delivery_channels": row.get("delivery_channels") or defaults["delivery_channels"],
            "email": row.get("email"),
            "webhook_url": row.get("webhook_url"),
            "discord_webhook_url": row.get("discord_webhook_url"),
            "telegram_chat_id": row.get("telegram_chat_id"),
        }
        return {
            "status": "ok",
            "preferences": prefs,
        }

    async def update_confidence_alert_preferences(
        self,
        user_id: str,
        preferences: ConfidenceAlertPreferences,
    ) -> dict:
        now = datetime.now(timezone.utc)
        payload = {
            "user_id": user_id,
            **preferences.model_dump(mode="json"),
            "updated_at": now,
        }
        await self.db["decision_alert_preferences"].update_one(
            {"user_id": user_id},
            {"$set": payload},
            upsert=True,
        )
        return {
            "status": "updated",
            "preferences": preferences.model_dump(mode="json"),
        }

    async def _send_email_alert(self, recipient: str, subject: str, body: str) -> str:
        if not settings.decision_alert_email_enabled:
            raise RuntimeError("email_adapter_disabled")
        if not settings.decision_alert_email_smtp_host or not settings.decision_alert_email_from:
            raise RuntimeError("email_adapter_not_configured")

        msg = EmailMessage()
        msg["From"] = settings.decision_alert_email_from
        msg["To"] = recipient
        msg["Subject"] = subject
        msg.set_content(body)

        def _send() -> None:
            if settings.decision_alert_email_use_ssl:
                with smtplib.SMTP_SSL(
                    settings.decision_alert_email_smtp_host,
                    settings.decision_alert_email_smtp_port,
                    timeout=15,
                ) as server:
                    if settings.decision_alert_email_smtp_username:
                        server.login(settings.decision_alert_email_smtp_username, settings.decision_alert_email_smtp_password)
                    server.send_message(msg)
                return

            with smtplib.SMTP(
                settings.decision_alert_email_smtp_host,
                settings.decision_alert_email_smtp_port,
                timeout=15,
            ) as server:
                if settings.decision_alert_email_use_starttls:
                    server.starttls()
                if settings.decision_alert_email_smtp_username:
                    server.login(settings.decision_alert_email_smtp_username, settings.decision_alert_email_smtp_password)
                server.send_message(msg)

        await asyncio.to_thread(_send)
        return "smtp_sent"

    async def _deliver_alert_channel(
        self,
        *,
        user_id: str,
        alert_id: str,
        decision_id: str,
        symbol: str,
        timeframe: str,
        confidence: float,
        threshold: float,
        message: str,
        channel: str,
        prefs: dict,
    ) -> dict[str, str]:
        now = datetime.now(timezone.utc)
        transitions: list[dict] = [{"status": "pending", "at": now}]

        existing_sent = await self.db["decision_alert_delivery_log"].find_one(
            {
                "user_id": user_id,
                "alert_id": alert_id,
                "channel": channel,
                "status": "sent",
            },
            {"_id": 1},
        )
        if existing_sent:
            status = "skipped"
            reason = "already_sent"
            transitions.append({"status": status, "at": datetime.now(timezone.utc), "reason": reason})
            await self.db["decision_alert_delivery_log"].insert_one(
                {
                    "alert_id": alert_id,
                    "decision_id": decision_id,
                    "user_id": user_id,
                    "channel": channel,
                    "status": status,
                    "reason": reason,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "confidence": round(confidence, 4),
                    "threshold": threshold,
                    "attempt_count": 0,
                    "transitions": transitions,
                    "created_at": datetime.now(timezone.utc),
                }
            )
            return {"channel": channel, "status": status, "reason": reason}

        status = "failed"
        reason = "delivery_failed"
        attempt_count = 0
        response_summary = ""
        max_attempts = max(1, int(settings.decision_alert_delivery_retry_max_attempts))

        for attempt in range(1, max_attempts + 1):
            attempt_count = attempt
            try:
                if channel == "in_app":
                    response_summary = "in_app_published"
                elif channel == "email":
                    recipient = str(prefs.get("email") or "").strip()
                    if not recipient:
                        raise RuntimeError("missing_email")
                    response_summary = await self._send_email_alert(
                        recipient=recipient,
                        subject=f"Trading Alert: {symbol} {timeframe}",
                        body=message,
                    )
                elif channel == "webhook":
                    webhook_url = str(prefs.get("webhook_url") or "").strip()
                    if not webhook_url:
                        raise RuntimeError("missing_webhook_url")
                    payload = {
                        "alert_id": alert_id,
                        "decision_id": decision_id,
                        "user_id": user_id,
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "confidence": round(confidence, 4),
                        "threshold": threshold,
                        "message": message,
                        "channel": channel,
                        "sent_at": datetime.now(timezone.utc).isoformat(),
                    }
                    async with httpx.AsyncClient(timeout=settings.decision_alert_webhook_timeout_seconds) as client:
                        webhook_response = await client.post(webhook_url, json=payload)
                        webhook_response.raise_for_status()
                        response_summary = f"http_{webhook_response.status_code}"
                elif channel == "discord":
                    discord_webhook_url = str(prefs.get("discord_webhook_url") or "").strip()
                    if not discord_webhook_url:
                        raise RuntimeError("missing_discord_webhook_url")
                    payload = {"content": f"**Trading Alert: {symbol} {timeframe}**\n{message}"}
                    async with httpx.AsyncClient(timeout=settings.decision_alert_webhook_timeout_seconds) as client:
                        webhook_response = await client.post(discord_webhook_url, json=payload)
                        webhook_response.raise_for_status()
                        response_summary = f"http_{webhook_response.status_code}"
                elif channel == "telegram":
                    telegram_chat_id = str(prefs.get("telegram_chat_id") or "").strip()
                    telegram_bot_token = str(settings.decision_alert_telegram_bot_token).strip()
                    if not telegram_chat_id or not telegram_bot_token:
                        raise RuntimeError("missing_telegram_config")
                    payload = {
                        "chat_id": telegram_chat_id,
                        "text": f"🚨 *Trading Alert: {symbol} {timeframe}*\n{message}",
                        "parse_mode": "Markdown"
                    }
                    async with httpx.AsyncClient(timeout=settings.decision_alert_webhook_timeout_seconds) as client:
                        telegram_response = await client.post(
                            f"https://api.telegram.org/bot{telegram_bot_token}/sendMessage",
                            json=payload
                        )
                        telegram_response.raise_for_status()
                        response_summary = f"http_{telegram_response.status_code}"
                else:
                    raise RuntimeError("unsupported_channel")

                status = "sent"
                reason = "ok"
                transitions.append(
                    {
                        "status": status,
                        "at": datetime.now(timezone.utc),
                        "attempt": attempt,
                        "provider": response_summary,
                    }
                )
                break
            except Exception as exc:
                reason = str(exc)
                transitions.append(
                    {
                        "status": "retrying" if attempt < max_attempts else "failed",
                        "at": datetime.now(timezone.utc),
                        "attempt": attempt,
                        "reason": reason,
                    }
                )
                if attempt < max_attempts:
                    await asyncio.sleep(float(settings.decision_alert_delivery_retry_backoff_seconds) * attempt)

        await self.db["decision_alert_delivery_log"].insert_one(
            {
                "alert_id": alert_id,
                "decision_id": decision_id,
                "user_id": user_id,
                "channel": channel,
                "status": status,
                "reason": reason,
                "symbol": symbol,
                "timeframe": timeframe,
                "confidence": round(confidence, 4),
                "threshold": threshold,
                "attempt_count": attempt_count,
                "provider_response": response_summary,
                "transitions": transitions,
                "created_at": datetime.now(timezone.utc),
            }
        )

        return {"channel": channel, "status": status, "reason": reason}

    async def get_confidence_alerts(
        self,
        user_id: str,
        limit: int = 20,
    ) -> dict:
        pref_result = await self.get_confidence_alert_preferences(user_id=user_id)
        prefs = pref_result.get("preferences") or ConfidenceAlertPreferences().model_dump(mode="json")

        if not prefs.get("enabled", True):
            return {
                "status": "ok",
                "count": 0,
                "items": [],
                "preferences": prefs,
            }

        comparator = str(prefs.get("comparator", "gte"))
        threshold = float(prefs.get("threshold", 0.7))
        query: dict = {"user_id": user_id}
        if comparator == "lte":
            query["recommendation.confidence"] = {"$lte": threshold}
        else:
            query["recommendation.confidence"] = {"$gte": threshold}

        if not bool(prefs.get("include_wait", False)):
            query["recommendation.action"] = {"$ne": "wait"}

        if prefs.get("symbol"):
            query["recommendation.symbol"] = prefs.get("symbol")
        if prefs.get("timeframe"):
            query["recommendation.timeframe"] = prefs.get("timeframe")

        rows = await self.history_repo.find_many(
            query,
            sort=[("created_at", -1)],
            limit=limit,
        )

        items: list[ConfidenceAlertItem] = []
        op = ">=" if comparator == "gte" else "<="
        channels = [str(c) for c in (prefs.get("delivery_channels") or ["in_app"])]
        for row in rows:
            rec = row.get("recommendation") or {}
            confidence = float(rec.get("confidence", 0.0) or 0.0)
            action = str(rec.get("action", "wait"))
            symbol = str(rec.get("symbol", "UNKNOWN/USDT"))
            timeframe = str(rec.get("timeframe", "1h"))
            decision_id = str(rec.get("signal_id", ""))
            message = (
                f"{action.upper()} confidence {confidence:.2f} {op} threshold {threshold:.2f}"
            )

            decision_updated_at = (
                self._to_utc(row.get("updated_at"))
                or self._to_utc(row.get("created_at"))
                or datetime.now(timezone.utc)
            )
            alert_id = f"al_{decision_id or 'unknown'}_{int(decision_updated_at.timestamp())}"
            delivery_status: list[dict[str, str | float]] = []
            for channel in channels:
                try:
                    delivery = await self._deliver_alert_channel(
                        user_id=user_id,
                        alert_id=alert_id,
                        decision_id=decision_id,
                        symbol=symbol,
                        timeframe=timeframe,
                        confidence=confidence,
                        threshold=threshold,
                        message=message,
                        channel=channel,
                        prefs=prefs,
                    )
                except Exception as exc:
                    logger.warning("decision_alert_channel_delivery_failed", exc_info=True)
                    delivery = {
                        "channel": channel,
                        "status": "failed",
                        "reason": str(exc),
                    }
                delivery_status.append(
                    {
                        "channel": delivery.get("channel", channel),
                        "status": delivery.get("status", "failed"),
                        "reason": delivery.get("reason", "delivery_failed"),
                    }
                )

            items.append(
                ConfidenceAlertItem(
                    decision_id=decision_id,
                    symbol=symbol,
                    timeframe=timeframe,
                    action=action,
                    confidence=round(confidence, 4),
                    threshold=threshold,
                    comparator=comparator,
                    message=message,
                    delivery=delivery_status,
                    timestamp=self._to_utc(row.get("created_at")) or datetime.now(timezone.utc),
                )
            )

        return {
            "status": "ok",
            "count": len(items),
            "items": [item.model_dump(mode="json") for item in items],
            "preferences": prefs,
        }

    async def get_alert_delivery_log(self, user_id: str, limit: int = 100) -> dict:
        cursor = self.db["decision_alert_delivery_log"].find(
            {"user_id": user_id},
            {"_id": 0},
        ).sort("created_at", -1).limit(limit)
        rows = await cursor.to_list(length=limit)
        return {
            "status": "ok",
            "count": len(rows),
            "items": rows,
        }

    async def dispatch_confidence_alerts(
        self,
        user_id: str,
        limit: int = 50,
        trigger: str = "manual",
    ) -> dict:
        result = await self.get_confidence_alerts(user_id=user_id, limit=limit)
        items = result.get("items") or []
        sent = 0
        failed = 0
        skipped = 0
        for item in items:
            for delivery in item.get("delivery") or []:
                status = str(delivery.get("status") or "").lower()
                if status == "sent":
                    sent += 1
                elif status == "failed":
                    failed += 1
                elif status == "skipped":
                    skipped += 1

        run_summary = {
            "type": "alert_dispatch",
            "user_id": user_id,
            "trigger": trigger,
            "alerts": len(items),
            "sent": sent,
            "failed": failed,
            "skipped": skipped,
            "created_at": datetime.now(timezone.utc),
        }
        await self.db["decision_operations_metrics"].insert_one(run_summary)

        await self._publish_realtime_event(
            user_id=user_id,
            event_type="decision_alerts_dispatched",
            payload={"summary": run_summary},
        )

        return {
            "status": "ok",
            "summary": run_summary,
            "count": result.get("count", 0),
            "items": items,
        }

    async def get_operational_metrics(
        self,
        user_id: str,
        hours: int = 24,
        limit: int = 100,
    ) -> dict:
        since = datetime.now(timezone.utc) - timedelta(hours=max(1, int(hours)))
        metrics_cursor = self.db["decision_operations_metrics"].find(
            {
                "user_id": user_id,
                "created_at": {"$gte": since},
            },
            {"_id": 0},
        ).sort("created_at", -1).limit(limit)
        metrics_rows = await metrics_cursor.to_list(length=limit)

        delivery_cursor = self.db["decision_alert_delivery_log"].find(
            {
                "user_id": user_id,
                "created_at": {"$gte": since},
            },
            {"_id": 0, "status": 1, "channel": 1, "attempt_count": 1},
        )
        delivery_rows = await delivery_cursor.to_list(length=5000)

        status_counts: dict[str, int] = defaultdict(int)
        channel_counts: dict[str, int] = defaultdict(int)
        retries_total = 0
        for row in delivery_rows:
            status_counts[str(row.get("status") or "unknown")] += 1
            channel_counts[str(row.get("channel") or "unknown")] += 1
            retries_total += max(0, int(row.get("attempt_count", 0) or 0) - 1)

        total_delivery = len(delivery_rows)
        sent = status_counts.get("sent", 0)
        failed = status_counts.get("failed", 0)
        delivery_success_rate = round((sent / total_delivery), 4) if total_delivery > 0 else 0.0
        delivery_failure_rate = round((failed / total_delivery), 4) if total_delivery > 0 else 0.0

        return {
            "status": "ok",
            "period": {
                "hours": max(1, int(hours)),
                "from": since,
                "to": datetime.now(timezone.utc),
            },
            "summary": {
                "total_delivery_events": total_delivery,
                "delivery_success_rate": delivery_success_rate,
                "delivery_failure_rate": delivery_failure_rate,
                "retry_events": retries_total,
                "status_counts": dict(status_counts),
                "channel_counts": dict(channel_counts),
            },
            "runs": metrics_rows,
        }

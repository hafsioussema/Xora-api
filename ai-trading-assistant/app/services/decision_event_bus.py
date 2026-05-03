"""In-memory event bus for user-scoped decision intelligence realtime events."""
from __future__ import annotations

import asyncio
import json
import structlog
import uuid
from collections import defaultdict
from datetime import date, datetime
from typing import Awaitable, Callable

from redis.asyncio import Redis

from app.config import settings

logger = structlog.get_logger(__name__)

DecisionEventCallback = Callable[[dict], Awaitable[None]]


def _json_default(value: object) -> str:
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    return str(value)


class DecisionEventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, set[DecisionEventCallback]] = defaultdict(set)
        self._lock = asyncio.Lock()
        self._instance_id = uuid.uuid4().hex
        self._redis: Redis | None = None
        self._redis_listener_task: asyncio.Task | None = None
        self._redis_ready = False

    async def _publish_local(self, user_id: str, event: dict) -> int:
        callbacks = list(self._subscribers.get(user_id, set()))
        if not callbacks:
            return 0

        delivered = 0
        for callback in callbacks:
            try:
                await callback(event)
                delivered += 1
            except Exception:
                logger.warning("decision_event_bus_callback_failed", exc_info=True)
        return delivered

    async def _ensure_redis_bridge(self) -> None:
        if not settings.decision_event_bus_use_redis or self._redis_ready:
            return

        try:
            self._redis = Redis.from_url(settings.redis_url, decode_responses=True)
            pubsub = self._redis.pubsub(ignore_subscribe_messages=True)
            await pubsub.subscribe(settings.decision_event_bus_channel)

            async def _listen() -> None:
                while True:
                    try:
                        message = await pubsub.get_message(timeout=1.0)
                        if not message or message.get("type") != "message":
                            await asyncio.sleep(0.05)
                            continue
                        raw = message.get("data")
                        if not isinstance(raw, str):
                            continue
                        payload = json.loads(raw)
                        if payload.get("source") == self._instance_id:
                            continue
                        user_id = str(payload.get("user_id") or "")
                        event = payload.get("event")
                        if not user_id or not isinstance(event, dict):
                            continue
                        await self._publish_local(user_id=user_id, event=event)
                    except asyncio.CancelledError:
                        raise
                    except Exception:
                        logger.warning("decision_event_bus_redis_listener_failed", exc_info=True)
                        await asyncio.sleep(0.25)

            self._redis_listener_task = asyncio.create_task(_listen())
            self._redis_ready = True
            logger.info("decision_event_bus_redis_enabled")
        except Exception:
            self._redis = None
            self._redis_listener_task = None
            self._redis_ready = False
            logger.warning("decision_event_bus_redis_unavailable_fallback_local", exc_info=True)

    async def subscribe(self, user_id: str, callback: DecisionEventCallback) -> int:
        await self._ensure_redis_bridge()
        async with self._lock:
            self._subscribers[user_id].add(callback)
            return len(self._subscribers[user_id])

    async def unsubscribe(self, user_id: str, callback: DecisionEventCallback) -> int:
        async with self._lock:
            callbacks = self._subscribers.get(user_id)
            if not callbacks:
                return 0
            callbacks.discard(callback)
            remaining = len(callbacks)
            if remaining == 0:
                self._subscribers.pop(user_id, None)
            return remaining

    async def publish(self, user_id: str, event: dict) -> int:
        await self._ensure_redis_bridge()
        delivered_local = await self._publish_local(user_id=user_id, event=event)

        if self._redis is not None:
            try:
                await self._redis.publish(
                    settings.decision_event_bus_channel,
                    json.dumps(
                        {
                            "source": self._instance_id,
                            "user_id": user_id,
                            "event": event,
                        },
                        default=_json_default,
                    ),
                )
            except Exception:
                logger.warning("decision_event_bus_redis_publish_failed", exc_info=True)
        return delivered_local


_event_bus: DecisionEventBus | None = None


def get_decision_event_bus() -> DecisionEventBus:
    global _event_bus
    if _event_bus is None:
        _event_bus = DecisionEventBus()
    return _event_bus

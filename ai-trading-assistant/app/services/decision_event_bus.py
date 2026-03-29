"""In-memory event bus for user-scoped decision intelligence realtime events."""
from __future__ import annotations

import asyncio
import logging
from collections import defaultdict
from typing import Awaitable, Callable

logger = logging.getLogger(__name__)

DecisionEventCallback = Callable[[dict], Awaitable[None]]


class DecisionEventBus:
    def __init__(self) -> None:
        self._subscribers: dict[str, set[DecisionEventCallback]] = defaultdict(set)
        self._lock = asyncio.Lock()

    async def subscribe(self, user_id: str, callback: DecisionEventCallback) -> int:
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


_event_bus: DecisionEventBus | None = None


def get_decision_event_bus() -> DecisionEventBus:
    global _event_bus
    if _event_bus is None:
        _event_bus = DecisionEventBus()
    return _event_bus

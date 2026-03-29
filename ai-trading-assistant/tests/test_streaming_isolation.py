"""Streaming isolation tests: one client disconnect must not cut others."""
import asyncio

import pytest

from app.services.websocket_manager import BinanceWebSocketManager


@pytest.mark.asyncio
async def test_unregister_one_listener_keeps_other_listener_active():
    manager = BinanceWebSocketManager()
    symbol = "BTC/USDT"
    calls: list[str] = []

    async def listener_a(_data: dict):
        calls.append("a")

    async def listener_b(_data: dict):
        calls.append("b")

    manager.register_listener(symbol, listener_a)
    manager.register_listener(symbol, listener_b)

    # Simulate active stream task for this symbol.
    keep_alive_task = asyncio.create_task(asyncio.sleep(60))
    manager.watchers[symbol] = keep_alive_task

    remaining = manager.unregister_listener(symbol, listener_a)
    assert remaining == 1
    assert symbol in manager.listeners
    assert symbol in manager.watchers

    # Remaining listener still receives updates.
    for listener in list(manager.listeners[symbol]):
        await listener({"symbol": symbol, "last": 100.0})

    assert calls == ["b"]

    keep_alive_task.cancel()
    try:
        await keep_alive_task
    except asyncio.CancelledError:
        pass

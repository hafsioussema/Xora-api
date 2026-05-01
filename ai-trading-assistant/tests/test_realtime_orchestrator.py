import asyncio

import pytest

from app.services.realtime_orchestrator import RealTimeOrchestrator


class _FakeCollection:
    async def find_one(self, *_args, **_kwargs):
        return None


class _FakeDB:
    def __getitem__(self, _name: str):
        return _FakeCollection()


class _FakeWebSocketManager:
    def __init__(self):
        self.watchers = {}

    async def stop_all_streams(self):
        return None

    async def close(self):
        return None

    def get_all_prices(self):
        return {}


@pytest.mark.asyncio
async def test_tracked_task_done_callback_records_failures():
    orch = RealTimeOrchestrator(_FakeDB())

    async def _boom():
        raise RuntimeError("boom")

    orch._create_tracked_task(_boom(), "unit:boom")
    for _ in range(20):
        if orch._background_task_metrics["failed"] >= 1:
            break
        await asyncio.sleep(0.01)

    assert orch._background_task_metrics["created"] == 1
    assert orch._background_task_metrics["failed"] == 1
    assert len(orch._background_tasks) == 0


@pytest.mark.asyncio
async def test_shutdown_cancels_pending_background_tasks():
    orch = RealTimeOrchestrator(_FakeDB())
    orch.ws_manager = _FakeWebSocketManager()

    cancel_seen = asyncio.Event()

    async def _pending():
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            cancel_seen.set()
            raise

    orch._create_tracked_task(_pending(), "unit:pending")
    await asyncio.sleep(0)

    await orch.shutdown()

    assert cancel_seen.is_set()
    assert orch._background_task_metrics["cancelled"] >= 1
    assert len(orch._background_tasks) == 0

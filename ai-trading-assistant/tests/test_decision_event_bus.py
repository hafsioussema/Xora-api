import pytest

from app.services.decision_event_bus import DecisionEventBus


@pytest.mark.asyncio
async def test_decision_event_bus_publish_subscribe_local_delivery():
    bus = DecisionEventBus()
    received: list[dict] = []

    async def callback(event: dict):
        received.append(event)

    await bus.subscribe("u1", callback)
    delivered = await bus.publish("u1", {"event_type": "decision_recommendation", "payload": {"x": 1}})

    assert delivered == 1
    assert len(received) == 1
    assert received[0]["event_type"] == "decision_recommendation"


@pytest.mark.asyncio
async def test_decision_event_bus_unsubscribe_stops_delivery():
    bus = DecisionEventBus()
    received: list[dict] = []

    async def callback(event: dict):
        received.append(event)

    await bus.subscribe("u1", callback)
    await bus.unsubscribe("u1", callback)
    delivered = await bus.publish("u1", {"event_type": "decision_recommendation"})

    assert delivered == 0
    assert received == []

import pytest
from fastapi import HTTPException

from app.routers import decisions
from app.repositories.decision_history_repo import DecisionHistoryRepository


@pytest.mark.asyncio
async def test_recommend_rate_limit_boundary(monkeypatch):
    monkeypatch.setattr(decisions.settings, "decision_recommend_rate_limit_requests", 2)
    monkeypatch.setattr(decisions.settings, "decision_recommend_rate_limit_window_seconds", 60)
    decisions._recommend_rate_windows.clear()

    await decisions._enforce_recommend_rate_limit("u1")
    await decisions._enforce_recommend_rate_limit("u1")

    with pytest.raises(HTTPException) as exc:
        await decisions._enforce_recommend_rate_limit("u1")

    assert exc.value.status_code == 429
    detail = exc.value.detail or {}
    assert detail.get("code") == "DECISION_RATE_LIMIT_EXCEEDED"


def test_invalid_history_cursor_rejected():
    with pytest.raises(ValueError):
        DecisionHistoryRepository._decode_cursor("not-a-valid-cursor")

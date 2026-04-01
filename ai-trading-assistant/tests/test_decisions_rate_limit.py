import pytest
from fastapi import HTTPException

from app.routers import decisions
from app.repositories.decision_history_repo import DecisionHistoryRepository


class _FakeRedis:
    def __init__(self):
        self._zsets: dict[str, dict[str, float]] = {}

    async def zremrangebyscore(self, key: str, _min: str, max_score: int):
        zset = self._zsets.get(key, {})
        self._zsets[key] = {member: score for member, score in zset.items() if score > float(max_score)}

    async def zcard(self, key: str) -> int:
        return len(self._zsets.get(key, {}))

    async def zrange(self, key: str, start: int, stop: int, withscores: bool = False):
        items = sorted(self._zsets.get(key, {}).items(), key=lambda item: item[1])
        stop_idx = None if stop == -1 else stop + 1
        selected = items[start:stop_idx]
        if withscores:
            return [(member, score) for member, score in selected]
        return [member for member, _score in selected]

    async def zadd(self, key: str, mapping: dict[str, int]):
        zset = self._zsets.setdefault(key, {})
        for member, score in mapping.items():
            zset[member] = float(score)

    async def expire(self, _key: str, _seconds: int):
        return True


@pytest.mark.asyncio
async def test_recommend_rate_limit_boundary(monkeypatch):
    monkeypatch.setattr(decisions.settings, "decision_recommend_rate_limit_requests", 2)
    monkeypatch.setattr(decisions.settings, "decision_recommend_rate_limit_window_seconds", 60)
    fake_redis = _FakeRedis()
    monkeypatch.setattr(decisions, "get_redis", lambda: fake_redis)

    await decisions._enforce_recommend_rate_limit("u1", "10.0.0.1")
    await decisions._enforce_recommend_rate_limit("u1", "10.0.0.1")

    with pytest.raises(HTTPException) as exc:
        await decisions._enforce_recommend_rate_limit("u1", "10.0.0.1")

    assert exc.value.status_code == 429
    detail = exc.value.detail or {}
    assert detail.get("code") == "DECISION_RATE_LIMIT_EXCEEDED"


@pytest.mark.asyncio
async def test_recommend_rate_limit_per_ip_dimension(monkeypatch):
    monkeypatch.setattr(decisions.settings, "decision_recommend_rate_limit_requests", 2)
    monkeypatch.setattr(decisions.settings, "decision_recommend_rate_limit_window_seconds", 60)
    fake_redis = _FakeRedis()
    monkeypatch.setattr(decisions, "get_redis", lambda: fake_redis)

    await decisions._enforce_recommend_rate_limit("u1", "10.0.0.9")
    await decisions._enforce_recommend_rate_limit("u2", "10.0.0.9")

    with pytest.raises(HTTPException) as exc:
        await decisions._enforce_recommend_rate_limit("u3", "10.0.0.9")

    detail = exc.value.detail or {}
    assert detail.get("code") == "DECISION_RATE_LIMIT_EXCEEDED"
    assert (detail.get("details") or {}).get("dimension") == "ip"


@pytest.mark.asyncio
async def test_recommend_rate_limit_per_user_dimension(monkeypatch):
    monkeypatch.setattr(decisions.settings, "decision_recommend_rate_limit_requests", 2)
    monkeypatch.setattr(decisions.settings, "decision_recommend_rate_limit_window_seconds", 60)
    fake_redis = _FakeRedis()
    monkeypatch.setattr(decisions, "get_redis", lambda: fake_redis)

    await decisions._enforce_recommend_rate_limit("u1", "10.0.0.1")
    await decisions._enforce_recommend_rate_limit("u1", "10.0.0.2")

    with pytest.raises(HTTPException) as exc:
        await decisions._enforce_recommend_rate_limit("u1", "10.0.0.3")

    detail = exc.value.detail or {}
    assert detail.get("code") == "DECISION_RATE_LIMIT_EXCEEDED"
    assert (detail.get("details") or {}).get("dimension") == "user"


def test_invalid_history_cursor_rejected():
    with pytest.raises(ValueError):
        DecisionHistoryRepository._decode_cursor("not-a-valid-cursor")

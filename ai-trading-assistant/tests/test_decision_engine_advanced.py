from datetime import datetime, timezone

import pytest

from app.services.decision_engine import DecisionEngineService


class _FakeCollection:
    async def find_one(self, *_args, **_kwargs):
        return None

    async def update_one(self, *_args, **_kwargs):
        return None

    async def insert_one(self, *_args, **_kwargs):
        return None


class _DB:
    def __getitem__(self, _name):
        return _FakeCollection()


@pytest.mark.asyncio
async def test_correlation_overlay_produces_metrics_for_reference_assets():
    svc = DecisionEngineService(_DB())

    async def _candles(symbol: str, timeframe: str, limit: int):
        _ = timeframe
        _ = limit
        base = [100 + i for i in range(60)]
        if symbol == "BTC/USDT":
            values = base
        elif symbol == "ETH/USDT":
            values = [v * 2 for v in base]
        else:
            values = [200 - i for i in range(60)]
        return [{"close": float(v), "timestamp": datetime.now(timezone.utc)} for v in values]

    svc.market_repo.get_candles = _candles
    overlay = await svc._get_correlation_overlay("BTC/USDT", "1h")

    assert overlay["count"] >= 1
    assert 0.0 <= overlay["avg_abs_corr"] <= 1.0
    assert 0.0 <= overlay["max_abs_corr"] <= 1.0


def test_explainability_alternative_scoring_non_template():
    svc = DecisionEngineService(_DB())
    reasons = ["Prediction=bullish (source=ml, confidence=0.81)"]
    risk_gate = {"status": "adjusted", "blocked_reasons": [], "adjusted_fields": {"forced_action": "wait"}}

    lines = svc._build_alternative_explanations(
        action="wait",
        confidence=0.81,
        risk_gate=risk_gate,
        reasons=reasons,
    )

    assert len(lines) == 2
    assert all("score=" in line for line in lines)
    assert any("risk_gate=adjusted" in line for line in lines)
from datetime import datetime, timezone, timedelta

import pytest

from app.models.decisions import DecisionRecommendRequest
from app.services.decision_engine import DecisionEngineService


class _FakeCollection:
    class _Cursor:
        def __init__(self, rows):
            self.rows = rows
            self._limit = None

        def sort(self, *_args, **_kwargs):
            return self

        def limit(self, value):
            self._limit = value
            return self

        async def to_list(self, length=None):
            cap = self._limit if self._limit is not None else length
            if cap is None:
                return self.rows
            return self.rows[:cap]

    def __init__(self):
        self.doc = None
        self.docs = []
        self.last_update = None

    async def find_one(self, *_args, **_kwargs):
        return self.doc

    async def update_one(self, _query, update, upsert=False):
        _ = upsert
        self.last_update = update
        return None

    async def insert_one(self, doc):
        self.docs.append(doc)
        return None

    def find(self, *_args, **_kwargs):
        return self._Cursor(self.docs)


class _DB:
    def __init__(self):
        self.collections = {
            "sandbox_portfolios": _FakeCollection(),
            "decision_history": _FakeCollection(),
            "decision_operations_metrics": _FakeCollection(),
            "decision_adaptive_weights": _FakeCollection(),
            "decision_alert_preferences": _FakeCollection(),
            "decision_alert_delivery_log": _FakeCollection(),
        }

    def __getitem__(self, name):
        return self.collections.setdefault(name, _FakeCollection())


@pytest.mark.asyncio
async def test_recommend_uses_server_portfolio_context_when_available():
    db = _DB()
    db["sandbox_portfolios"].doc = {
        "user_id": "u1",
        "usdt_balance": 2000.0,
        "positions": {
            "BTC": {"amount": 1.0, "avg_price": 1000.0},
        },
    }

    svc = DecisionEngineService(db)

    async def _predict(**_kwargs):
        return {"status": "predicted", "prediction": "bullish", "confidence": 0.8, "source": "ml"}

    captured_risk_kwargs = {}

    async def _risk(**kwargs):
        captured_risk_kwargs.update(kwargs)
        return {
            "status": "completed",
            "risk_score": 30.0,
            "risk_level": "moderate",
            "drawdown": {"breach": False, "drawdown_pct": 1.0},
            "allocation": {"target_exposure_pct": 25.0},
            "stop_loss": {"stop_loss_price": 900.0, "take_profit_price": 1200.0},
        }

    async def _save(_doc):
        return "ok"

    svc.prediction_orchestrator.predict = _predict
    svc.risk_orchestrator.evaluate = _risk
    svc.history_repo.create_entry = _save

    await svc.recommend(
        user_id="u1",
        body=DecisionRecommendRequest(
            symbol="BTC/USDT",
            timeframe="1h",
            portfolio_value=10000.0,
            current_exposure_pct=0.0,
            peak_portfolio_value=10000.0,
            current_portfolio_value=10000.0,
        ),
    )

    assert round(float(captured_risk_kwargs["portfolio_value"]), 4) == 3000.0
    assert round(float(captured_risk_kwargs["current_exposure_pct"]), 4) == round((1000.0 / 3000.0) * 100.0, 4)


@pytest.mark.asyncio
async def test_auto_resolve_tracks_missing_market_data_reason():
    db = _DB()
    svc = DecisionEngineService(db)

    async def _find_many(_query, **_kwargs):
        return [
            {
                "recommendation": {
                    "signal_id": "sig1",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "stop_loss": 900.0,
                    "take_profit": 1200.0,
                },
                "outcome": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        ]

    async def _update_outcome(**_kwargs):
        return 1

    async def _latest_missing(**_kwargs):
        return None

    svc.history_repo.find_many = _find_many
    svc.history_repo.update_outcome = _update_outcome
    svc.market_repo.get_latest = _latest_missing

    result = await svc.auto_resolve_pending_outcomes(user_id="u1", lookback_hours=24, limit=10)

    summary = result["summary"]
    assert summary["resolved"] == 0
    assert summary["skipped"] == 1
    assert summary["skipped_reasons"]["market_data_missing"] == 1


@pytest.mark.asyncio
async def test_auto_resolve_resolves_take_profit_hit():
    db = _DB()
    svc = DecisionEngineService(db)

    async def _find_many(_query, **_kwargs):
        return [
            {
                "recommendation": {
                    "signal_id": "sig2",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "stop_loss": 900.0,
                    "take_profit": 1200.0,
                },
                "outcome": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        ]

    updates = []

    async def _update_outcome(**kwargs):
        updates.append(kwargs)
        return 1

    async def _latest(**_kwargs):
        return {
            "high": 1250.0,
            "low": 950.0,
            "close": 1210.0,
            "timestamp": datetime.now(timezone.utc),
        }

    svc.history_repo.find_many = _find_many
    svc.history_repo.update_outcome = _update_outcome
    svc.market_repo.get_latest = _latest

    result = await svc.auto_resolve_pending_outcomes(user_id="u1", lookback_hours=24, limit=10)

    assert result["summary"]["resolved"] == 1
    assert updates and updates[0]["outcome"] == "profit"


@pytest.mark.asyncio
async def test_auto_resolve_skips_stale_market_data():
    db = _DB()
    svc = DecisionEngineService(db)

    async def _find_many(_query, **_kwargs):
        return [
            {
                "recommendation": {
                    "signal_id": "sig3",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "stop_loss": 900.0,
                    "take_profit": 1200.0,
                },
                "outcome": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            }
        ]

    async def _latest(**_kwargs):
        return {
            "high": 1190.0,
            "low": 950.0,
            "close": 1180.0,
            "timestamp": datetime.now(timezone.utc) - timedelta(hours=24),
        }

    svc.history_repo.find_many = _find_many
    svc.market_repo.get_latest = _latest

    result = await svc.auto_resolve_pending_outcomes(user_id="u1", lookback_hours=24, limit=10)

    assert result["summary"]["resolved"] == 0
    assert result["summary"]["skipped_reasons"]["market_data_stale"] == 1


@pytest.mark.asyncio
async def test_auto_resolve_batches_market_fetch_by_symbol_timeframe_group():
    db = _DB()
    svc = DecisionEngineService(db)

    async def _find_many(_query, **_kwargs):
        return [
            {
                "recommendation": {
                    "signal_id": "sig_group_1",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "stop_loss": 900.0,
                    "take_profit": 1200.0,
                },
                "outcome": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "recommendation": {
                    "signal_id": "sig_group_2",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "stop_loss": 900.0,
                    "take_profit": 1200.0,
                },
                "outcome": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
            {
                "recommendation": {
                    "signal_id": "sig_group_3",
                    "symbol": "ETH/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "stop_loss": 900.0,
                    "take_profit": 1200.0,
                },
                "outcome": "pending",
                "created_at": datetime.now(timezone.utc).isoformat(),
            },
        ]

    latest_calls: list[tuple[str, str]] = []

    async def _latest(symbol, timeframe, **_kwargs):
        latest_calls.append((symbol, timeframe))
        return {
            "high": 1250.0,
            "low": 950.0,
            "close": 1210.0,
            "timestamp": datetime.now(timezone.utc),
        }

    async def _update_outcome(**_kwargs):
        return 1

    svc.history_repo.find_many = _find_many
    svc.market_repo.get_latest = _latest
    svc.history_repo.update_outcome = _update_outcome

    result = await svc.auto_resolve_pending_outcomes(user_id="u1", lookback_hours=24, limit=10)

    assert result["summary"]["checked"] == 3
    assert result["summary"]["resolved"] == 3
    # One market fetch for BTC/USDT-1h group and one for ETH/USDT-1h group.
    assert len(latest_calls) == 2
    assert set(latest_calls) == {("BTC/USDT", "1h"), ("ETH/USDT", "1h")}


def test_pearson_corr_is_stable_for_large_offset_series():
    base = 1_000_000_000_000.0
    x = [base + float(i) for i in range(1, 300)]
    y = [3.0 * value + 7.0 for value in x]

    corr = DecisionEngineService._pearson_corr(x, y)

    assert corr is not None
    assert corr > 0.999999999


def test_pearson_corr_returns_none_for_constant_series():
    x = [42.0] * 50
    y = [13.0] * 50

    corr = DecisionEngineService._pearson_corr(x, y)

    assert corr is None

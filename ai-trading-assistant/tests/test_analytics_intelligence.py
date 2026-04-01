"""Tests for analytics intelligence service (Epic 3)."""

from datetime import datetime, timezone, timedelta

import pytest

from app.services.analytics_intelligence import AnalyticsIntelligenceService


class _FakeCursor:
    def __init__(self, rows):
        self.rows = rows
        self._limit = None

    def sort(self, _key, _direction):
        return self

    def limit(self, value):
        self._limit = value
        return self

    async def to_list(self, length=None):
        cap = self._limit if self._limit is not None else length
        if cap is None:
            return self.rows
        return self.rows[:cap]


class _FakeCollection:
    def __init__(self, rows=None):
        self.rows = rows or []
        self.inserted = []

    def find(self, query):
        filtered = []
        for row in self.rows:
            if query.get("user_id") and row.get("user_id") != query.get("user_id"):
                continue
            if query.get("status") and row.get("status") != query.get("status"):
                continue
            if query.get("symbol") and row.get("symbol") != query.get("symbol"):
                continue
            if query.get("timeframe") and row.get("timeframe") != query.get("timeframe"):
                continue
            created_query = query.get("created_at") or {}
            created = row.get("created_at")
            if created_query.get("$gte") and created < created_query["$gte"]:
                continue
            if created_query.get("$lte") and created > created_query["$lte"]:
                continue
            filtered.append(row)
        return _FakeCursor(filtered)

    async def insert_one(self, doc):
        self.inserted.append(doc)
        self.rows.insert(0, doc)

    async def distinct(self, key, query):
        values = set()
        for row in self.rows:
            if row.get("status") != query.get("status"):
                continue
            value = row.get(key)
            if value is not None:
                values.add(value)
        return list(values)


class _FakeDB:
    def __init__(self, backtests_rows=None, weekly_rows=None):
        self.backtests = _FakeCollection(backtests_rows)
        self.weekly = _FakeCollection(weekly_rows)

    def __getitem__(self, name):
        if name == "backtests":
            return self.backtests
        if name == "weekly_analytics_reports":
            return self.weekly
        raise KeyError(name)


@pytest.mark.asyncio
async def test_regime_comparison_returns_grouped_items():
    now = datetime.now(timezone.utc)
    db = _FakeDB(
        backtests_rows=[
            {
                "user_id": "u1",
                "status": "completed",
                "symbol": "BTC/USDT",
                "timeframe": "1h",
                "created_at": now,
                "results": {"sharpe_ratio": 1.3, "max_drawdown_pct": 5.0, "total_return_pct": 11.0, "win_rate": 0.6, "profit_factor": 1.8},
                "trades": [],
            },
            {
                "user_id": "u1",
                "status": "completed",
                "symbol": "BTC/USDT",
                "timeframe": "1h",
                "created_at": now - timedelta(hours=1),
                "results": {"sharpe_ratio": 0.2, "max_drawdown_pct": 24.0, "total_return_pct": -10.0, "win_rate": 0.4, "profit_factor": 0.8},
                "trades": [],
            },
        ]
    )

    svc = AnalyticsIntelligenceService(db)
    payload = await svc.get_regime_comparison("u1", symbol="BTC/USDT", timeframe="1h")

    assert payload["status"] == "ok"
    assert payload["count"] >= 1
    regimes = {item["regime"] for item in payload["items"]}
    assert "trending" in regimes or "high_volatility" in regimes


@pytest.mark.asyncio
async def test_heatmaps_cover_hour_day_timeframe_asset():
    now = datetime.now(timezone.utc)
    db = _FakeDB(
        backtests_rows=[
            {
                "user_id": "u1",
                "status": "completed",
                "symbol": "ETH/USDT",
                "timeframe": "4h",
                "created_at": now,
                "results": {"total_return_pct": 5.0},
                "trades": [
                    {
                        "entry_time": (now - timedelta(hours=2)).isoformat(),
                        "exit_time": now.isoformat(),
                        "pnl_pct": 1.5,
                    },
                    {
                        "entry_time": (now - timedelta(hours=10)).isoformat(),
                        "exit_time": (now - timedelta(hours=9)).isoformat(),
                        "pnl_pct": -0.5,
                    },
                ],
            }
        ]
    )

    svc = AnalyticsIntelligenceService(db)
    payload = await svc.get_performance_heatmaps("u1")

    assert payload["status"] == "ok"
    assert len(payload["hour_of_day"]) == 24
    assert len(payload["day_of_week"]) == 7
    assert len(payload["timeframe"]) >= 1
    assert len(payload["asset"]) >= 1


@pytest.mark.asyncio
async def test_generate_store_and_list_weekly_reports():
    now = datetime.now(timezone.utc)
    db = _FakeDB(
        backtests_rows=[
            {
                "backtest_id": "bt_1",
                "user_id": "u1",
                "status": "completed",
                "symbol": "BTC/USDT",
                "timeframe": "1h",
                "created_at": now - timedelta(days=2),
                "results": {
                    "total_return_pct": 12.0,
                    "sharpe_ratio": 1.1,
                    "win_rate": 0.58,
                    "profit_factor": 1.6,
                    "total_trades": 24,
                },
                "trades": [],
            }
        ]
    )

    svc = AnalyticsIntelligenceService(db)

    report = await svc.generate_and_store_weekly_report("u1", lookback_days=7, trigger="manual")
    assert report["user_id"] == "u1"
    assert report["summary"]["total_backtests"] == 1
    assert report["trigger"] == "manual"

    listed = await svc.list_weekly_reports("u1", limit=10)
    assert listed["status"] == "ok"
    assert listed["count"] == 1

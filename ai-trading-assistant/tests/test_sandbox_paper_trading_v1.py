"""Contract tests for Sandbox paper-trading execution helpers."""
import asyncio
import pytest

from app.services.sandbox import SandboxService


class _FakeCursor:
    def __init__(self, items):
        self.items = list(items)

    def sort(self, key, direction):
        reverse = direction < 0
        self.items = sorted(self.items, key=lambda row: row.get(key) or 0, reverse=reverse)
        return self

    def limit(self, count):
        self.items = self.items[:count]
        return self

    async def to_list(self, length=None):
        if length is None:
            return list(self.items)
        return list(self.items[:length])


class _PortfolioCollection:
    def __init__(self, document=None):
        self.document = document or {
            "user_id": "u1",
            "usdt_balance": 1000.0,
            "positions": {},
            "trade_summary": {"count": 0, "last_trade": None},
            "order_summary": {"count": 0, "last_order": None},
        }
        self.last_update = None
        self.deleted = False

    async def find_one(self, _query):
        return self.document

    async def insert_one(self, doc):
        self.document = dict(doc)
        return None

    async def update_one(self, _query, update):
        self.last_update = update
        set_values = update.get("$set", {})
        for key, value in set_values.items():
            parts = key.split(".")
            target = self.document
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            target[parts[-1]] = value
        for key, value in update.get("$inc", {}).items():
            parts = key.split(".")
            target = self.document
            for part in parts[:-1]:
                target = target.setdefault(part, {})
            target[parts[-1]] = float(target.get(parts[-1], 0) or 0) + float(value)
        return None

    async def delete_one(self, _query):
        self.deleted = True
        return None


class _HistoryCollection:
    def __init__(self, rows=None):
        self.rows = list(rows or [])
        self.inserted = []

    async def insert_one(self, doc):
        self.inserted.append(doc)
        self.rows.append(doc)
        return None

    def find(self, _query):
        return _FakeCursor(self.rows)


class _StrategySignalsCollection:
    def __init__(self):
        self.last_update = None

    async def update_one(self, _query, update):
        self.last_update = update
        return None


class _FakeDB:
    def __init__(self, portfolio=None, trade_history=None, order_history=None):
        self.portfolio = _PortfolioCollection(portfolio)
        self.trade_history = _HistoryCollection(trade_history)
        self.order_history = _HistoryCollection(order_history)
        self.signals = _StrategySignalsCollection()

    def __getitem__(self, name: str):
        if name == "sandbox_portfolios":
            return self.portfolio
        if name == "sandbox_trade_history":
            return self.trade_history
        if name == "sandbox_order_history":
            return self.order_history
        if name == "strategy_signals":
            return self.signals
        return _HistoryCollection()


@pytest.mark.asyncio
async def test_get_balance_returns_expected_shape():
    svc = SandboxService(_FakeDB())

    async def _portfolio(_uid: str):
        return {
            "usdt_balance": 9000.0,
            "positions_value": 1200.0,
            "total_value": 10200.0,
            "positions": {},
            "trades": [],
        }

    svc.get_portfolio = _portfolio

    result = await svc.get_balance("u1")
    assert result["status"] == "success"
    assert result["usdt_balance"] == 9000.0
    assert result["positions_value"] == 1200.0
    assert result["total_value"] == 10200.0


@pytest.mark.asyncio
async def test_get_positions_returns_count_and_payload():
    svc = SandboxService(_FakeDB())

    async def _portfolio(_uid: str):
        return {
            "positions": {
                "BTC": {"amount": 0.2, "avg_price": 60000.0},
                "ETH": {"amount": 1.5, "avg_price": 3000.0},
            }
        }

    svc.get_portfolio = _portfolio

    result = await svc.get_positions("u1")
    assert result["status"] == "success"
    assert result["count"] == 2
    assert "BTC" in result["positions"]


@pytest.mark.asyncio
async def test_close_position_sells_full_amount():
    svc = SandboxService(_FakeDB())

    async def _portfolio(_uid: str):
        return {
            "positions": {
                "BTC": {"amount": 0.25, "avg_price": 58000.0}
            }
        }

    calls = {}

    async def _execute_trade(**kwargs):
        calls.update(kwargs)
        return {"status": "success", "trade_id": "sbx_123"}

    svc.get_portfolio = _portfolio
    svc.execute_trade = _execute_trade

    result = await svc.close_position("BTC/USDT", user_id="u1")

    assert result["status"] == "success"
    assert result["closed_position"] is True
    assert calls["action"] == "sell"
    assert calls["amount"] == 0.25


@pytest.mark.asyncio
async def test_close_position_errors_when_no_position():
    svc = SandboxService(_FakeDB())

    async def _portfolio(_uid: str):
        return {"positions": {}}

    svc.get_portfolio = _portfolio

    result = await svc.close_position("BTC/USDT", user_id="u1")

    assert result["status"] == "error"
    assert "No open position" in result["message"]


@pytest.mark.asyncio
async def test_execute_trade_emits_filled_order_state_machine():
    db = _FakeDB()
    svc = SandboxService(db)

    async def _portfolio(_uid: str):
        return {
            "usdt_balance": 20000.0,
            "positions": {},
        }

    async def _price(_symbol: str):
        return 100.0

    svc.get_portfolio = _portfolio
    svc._get_current_price = _price

    result = await svc.execute_trade(
        symbol="BTC/USDT",
        action="buy",
        amount=0.1,
        user_id="u1",
    )

    assert result["status"] == "success"
    assert result["order_status"] == "filled"
    assert result["order"]["status"] == "filled"
    transitions = result["order"]["state_transitions"]
    assert transitions[0]["status"] == "pending"
    assert transitions[1]["status"] == "filled"


@pytest.mark.asyncio
async def test_execute_trade_insufficient_funds_creates_rejected_order():
    db = _FakeDB()
    svc = SandboxService(db)

    async def _portfolio(_uid: str):
        return {
            "usdt_balance": 10.0,
            "positions": {},
        }

    async def _price(_symbol: str):
        return 1000.0

    svc.get_portfolio = _portfolio
    svc._get_current_price = _price

    result = await svc.execute_trade(
        symbol="BTC/USDT",
        action="buy",
        amount=1.0,
        user_id="u1",
    )

    assert result["status"] == "error"
    assert result["order_status"] == "rejected"
    assert result["order"]["status"] == "rejected"
    transitions = result["order"]["state_transitions"]
    assert transitions[0]["status"] == "pending"
    assert transitions[1]["status"] == "rejected"


@pytest.mark.asyncio
async def test_get_trades_prefers_orders_source():
    db = _FakeDB(
        order_history=[
            {"order_id": "o1", "status": "filled", "side": "buy", "symbol": "BTC/USDT", "created_at": 3},
            {"order_id": "o2", "status": "partial", "side": "sell", "symbol": "ETH/USDT", "created_at": 5},
        ]
    )
    svc = SandboxService(db)
    result = await svc.get_trades("u1", limit=10)

    assert result["status"] == "success"
    assert result["source"] == "orders"
    assert result["count"] == 2


@pytest.mark.asyncio
async def test_get_trades_supports_filters_and_sorting():
    db = _FakeDB(
        order_history=[
            {
                "order_id": "o1",
                "status": "filled",
                "side": "buy",
                "symbol": "BTC/USDT",
                "created_at": 3,
                "filled_amount": 0.1,
            },
            {
                "order_id": "o2",
                "status": "partial",
                "side": "sell",
                "symbol": "ETH/USDT",
                "created_at": 5,
                "filled_amount": 1.2,
            },
        ],
    )
    svc = SandboxService(db)
    result = await svc.get_trades(
        "u1",
        limit=10,
        side="sell",
        status="partial",
        symbol="ETH/USDT",
        sort_by="created_at",
        sort_dir="desc",
    )

    assert result["status"] == "success"
    assert result["count"] == 1
    assert result["items"][0]["order_id"] == "o2"


@pytest.mark.asyncio
async def test_execute_trade_records_history_outside_portfolio_document():
    db = _FakeDB(
        portfolio={
            "user_id": "u1",
            "usdt_balance": 20000.0,
            "positions": {},
            "trade_summary": {"count": 0, "last_trade": None},
            "order_summary": {"count": 0, "last_order": None},
        }
    )
    svc = SandboxService(db)

    async def _portfolio(_uid: str):
        return db.portfolio.document

    async def _price(_symbol: str):
        return 100.0

    svc.get_portfolio = _portfolio
    svc._get_current_price = _price

    result = await svc.execute_trade(
        symbol="BTC/USDT",
        action="buy",
        amount=0.1,
        user_id="u1",
    )

    assert result["status"] == "success"
    assert "trades" not in db.portfolio.last_update
    assert "orders" not in db.portfolio.last_update
    assert db.trade_history.inserted[-1]["trade_id"] == result["trade_id"]
    assert db.order_history.inserted[-1]["order_id"] == result["order_id"]
    assert db.portfolio.document["trade_summary"]["count"] == 1
    assert db.portfolio.document["order_summary"]["count"] == 1
    assert db.portfolio.document["trade_summary"]["last_trade"]["trade_id"] == result["trade_id"]
    assert db.portfolio.document["order_summary"]["last_order"]["order_id"] == result["order_id"]


@pytest.mark.asyncio
async def test_execute_trade_partial_fill_returns_partial_status_and_metadata():
    db = _FakeDB(
        portfolio={
            "user_id": "u1",
            "usdt_balance": 10000.0,
            "positions": {},
            "trade_summary": {"count": 0, "last_trade": None},
            "order_summary": {"count": 0, "last_order": None},
        }
    )
    svc = SandboxService(db)

    async def _portfolio(_uid: str):
        return {
            "usdt_balance": 10000.0,
            "positions": {},
        }

    async def _price(_symbol: str):
        return 100.0

    svc.get_portfolio = _portfolio
    svc._get_current_price = _price

    result = await svc.execute_trade(
        symbol="BTC/USDT",
        action="buy",
        amount=10.0,
        user_id="u1",
        allow_partial=True,
        partial_fill_ratio=0.4,
        fee_bps=20,
        slippage_bps=8,
        spread_bps=2,
        simulate_latency_ms=1,
    )

    assert result["status"] == "success"
    assert result["order_status"] == "partial"
    assert result["filled_amount"] == pytest.approx(4.0)
    assert result["remaining_amount"] == pytest.approx(6.0)
    assert result["execution"]["fee_bps"] == 20
    assert result["execution"]["slippage_bps"] == 8
    assert result["execution"]["spread_bps"] == 2
    assert result["execution"]["simulated_latency_ms"] == 1
    assert db.trade_history.inserted[-1]["trade_id"] == result["trade_id"]
    assert db.order_history.inserted[-1]["trade_id"] == result["trade_id"]


@pytest.mark.asyncio
async def test_cached_price_lookup_reuses_recent_value():
    db = _FakeDB()
    svc = SandboxService(db)
    calls = []

    async def _get_latest(symbol: str, timeframe: str = "1h"):
        calls.append((symbol, timeframe))
        return {"close": 123.45}

    svc.market_repo.get_latest = _get_latest

    first = await svc._get_current_price_cached("BTC")
    second = await svc._get_current_price_cached("BTC/USDT")

    assert first == pytest.approx(123.45)
    assert second == pytest.approx(123.45)
    assert calls == [("BTC/USDT", "1h")]


@pytest.mark.asyncio
async def test_get_portfolio_bounded_price_lookup_concurrency():
    class _PortfolioCollection:
        async def find_one(self, _query):
            return {
                "user_id": "u1",
                "usdt_balance": 1000.0,
                "positions": {
                    "BTC/USDT": {"amount": 1.0, "avg_price": 100.0},
                    "ETH/USDT": {"amount": 2.0, "avg_price": 200.0},
                    "SOL/USDT": {"amount": 3.0, "avg_price": 50.0},
                    "ADA/USDT": {"amount": 4.0, "avg_price": 25.0},
                },
                "trades": [],
                "orders": [],
            }

        async def insert_one(self, _doc):
            return None

    class _PortfolioDB:
        def __init__(self):
            self.collection = _PortfolioCollection()

        def __getitem__(self, _name: str):
            return self.collection

    svc = SandboxService(_PortfolioDB())
    svc.price_lookup_concurrency = 2

    active = 0
    max_active = 0
    calls = []

    async def _price_lookup(symbol: str):
        nonlocal active, max_active
        calls.append(symbol)
        active += 1
        max_active = max(max_active, active)
        try:
            await asyncio.sleep(0.01)
            return 100.0
        finally:
            active -= 1

    svc._get_current_price_cached = _price_lookup

    result = await svc.get_portfolio("u1")

    assert len(result["positions"]) == 4
    assert max_active <= 2
    assert len(calls) == 4

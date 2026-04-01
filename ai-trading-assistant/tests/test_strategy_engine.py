"""Contract tests for strategy signal sizing."""
import pytest

from app.services.strategy_engine import StrategyService


class _PortfolioCollection:
    def __init__(self, document):
        self.document = document

    async def find_one(self, _query):
        return self.document


class _FakeCollection:
    def __init__(self):
        self.last_query = None


class _FakeDB:
    def __init__(self, portfolio_document):
        self.portfolio_collection = _PortfolioCollection(portfolio_document)
        self.strategies_collection = _FakeCollection()
        self.signals_collection = _FakeCollection()

    def __getitem__(self, name: str):
        if name == "sandbox_portfolios":
            return self.portfolio_collection
        if name == "strategies":
            return self.strategies_collection
        if name == "strategy_signals":
            return self.signals_collection
        return _FakeCollection()


@pytest.mark.asyncio
async def test_evaluate_strategy_computes_suggested_qty_from_risk_capital():
    db = _FakeDB(
        {
            "user_id": "u1",
            "usdt_balance": 10000.0,
            "positions": {},
        }
    )
    svc = StrategyService(db)

    strategy = {
        "strategy_id": "str_1",
        "user_id": "u1",
        "status": "active",
        "symbol": "BTC/USDT",
        "timeframe": "1h",
        "entry_rules": {"price_above_sma": 5},
        "exit_rules": {"take_profit_pct": 5.0, "stop_loss_pct": 2.0},
        "position_sizing": {"method": "percent", "risk_percent": 2.0},
        "stats": {},
    }
    captured_signal = {}

    async def _get_by_id(strategy_id: str, user_id: str | None = None):
        return strategy if strategy_id == "str_1" and user_id == "u1" else None

    async def _create_signal(doc: dict):
        captured_signal.update(doc)
        return "sig_1"

    async def _update_strategy(*_args, **_kwargs):
        return 1

    async def _get_candles(symbol: str, timeframe: str, limit: int = 120):
        assert symbol == "BTC/USDT"
        assert timeframe == "1h"
        return [
            {
                "close": float(price),
                "high": float(price) + 1.0,
                "low": float(price) - 1.0,
                "volume": 1000.0,
            }
            for price in range(250, 130, -1)
        ]

    svc.strategies_repo.get_by_id = _get_by_id
    svc.signals_repo.create_signal = _create_signal
    svc.strategies_repo.update_strategy = _update_strategy
    svc.market_repo.get_candles = _get_candles

    signal = await svc.evaluate_strategy("str_1", user_id="u1")

    assert signal is not None
    assert signal["entry_price"] == pytest.approx(250.0)
    assert signal["risk_amount_usd"] == pytest.approx(200.0)
    assert signal["suggested_qty"] == pytest.approx(0.8)
    assert captured_signal["risk_amount_usd"] == pytest.approx(200.0)
    assert captured_signal["suggested_qty"] == pytest.approx(0.8)
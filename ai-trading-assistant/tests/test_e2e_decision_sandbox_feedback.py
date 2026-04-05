"""Integrated P1 flow test: decision -> simulated order -> position update -> feedback."""
import pytest

from app.models.decisions import DecisionOutcomeUpdateRequest, DecisionRecommendRequest
from app.services.decision_engine import DecisionEngineService
from app.services.sandbox import SandboxService


class _SandboxCollection:
    def __init__(self):
        self.last_update = None

    async def find_one(self, _query):
        return None

    async def insert_one(self, _doc):
        return None

    async def update_one(self, _query, update):
        self.last_update = update
        return None


class _StrategySignalsCollection:
    async def update_one(self, _query, _update):
        return None


class _E2EDB:
    def __init__(self):
        self.sandbox = _SandboxCollection()
        self.signals = _StrategySignalsCollection()

    def __getitem__(self, name: str):
        if name == "sandbox_portfolios":
            return self.sandbox
        if name == "strategy_signals":
            return self.signals
        return {}


@pytest.mark.asyncio
async def test_e2e_decision_order_position_feedback_flow():
    db = _E2EDB()

    # 1) Decision recommendation
    decision_svc = DecisionEngineService(db)

    async def _predict(**_kwargs):
        return {
            "status": "predicted",
            "prediction": "bullish",
            "confidence": 0.84,
            "source": "ml",
        }

    async def _risk(**_kwargs):
        return {
            "status": "completed",
            "risk_score": 35.0,
            "risk_level": "moderate",
            "drawdown": {"breach": False, "drawdown_pct": 1.8},
            "allocation": {"target_exposure_pct": 15.0},
            "stop_loss": {
                "stop_loss_price": 58000.0,
                "take_profit_price": 64000.0,
            },
        }

    saved = {}

    async def _save(doc: dict):
        saved.update(doc)
        return "id_1"

    async def _get_by_signal_id(signal_id: str, user_id: str):
        rec = (saved.get("recommendation") or {}).copy()
        if rec.get("signal_id") != signal_id:
            return None
        return {
            "user_id": user_id,
            "recommendation": rec,
            "outcome": "pending",
        }

    async def _update_outcome(**_kwargs):
        return 1

    decision_svc.prediction_orchestrator.predict = _predict
    decision_svc.risk_orchestrator.evaluate = _risk
    decision_svc.history_repo.create_entry = _save
    decision_svc.history_repo.get_by_signal_id = _get_by_signal_id
    decision_svc.history_repo.update_outcome = _update_outcome

    decision = await decision_svc.recommend(
        user_id="u1",
        body=DecisionRecommendRequest(symbol="BTC/USDT", timeframe="1h", current_exposure_pct=2.0),
    )
    rec = decision["recommendation"]
    decision_id = rec["signal_id"]
    assert decision["status"] == "recommended"
    assert rec["action"] in ("buy", "wait")

    # 2) Simulated order
    sandbox_svc = SandboxService(db)

    async def _portfolio(_uid: str):
        return {
            "usdt_balance": 20000.0,
            "positions": {},
        }

    async def _price(_symbol: str):
        return 60000.0

    sandbox_svc.get_portfolio = _portfolio
    sandbox_svc._get_current_price = _price

    order = await sandbox_svc.execute_trade(
        symbol="BTC/USDT",
        action="buy",
        amount=0.1,
        user_id="u1",
        signal_id=decision_id,
    )
    assert order["status"] == "success"
    assert order["order_status"] == "filled"

    # 3) Position update (stored via sandbox update payload)
    update = db.sandbox.last_update
    assert update is not None
    assert "$set" in update and "positions.BTC" in update["$set"]

    # 4) Feedback outcome
    feedback = await decision_svc.record_outcome(
        user_id="u1",
        decision_id=decision_id,
        payload=DecisionOutcomeUpdateRequest(outcome="profit", user_action="accepted"),
    )
    assert feedback["status"] == "updated"
    assert feedback["outcome"] == "profit"

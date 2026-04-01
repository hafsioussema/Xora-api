"""Contract tests for Decision Engine V1 (P0 J3)."""
import pytest

from app.models.decisions import (
    ConfidenceAlertPreferences,
    DecisionOutcomeUpdateRequest,
    DecisionRecommendRequest,
)
from app.services.decision_engine import DecisionEngineService


class _FakeDB:
    class _Coll:
        def __init__(self):
            self.doc = None
            self.docs = []

        class _Cursor:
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

        async def find_one(self, _query, _projection=None):
            return self.doc

        async def update_one(self, _query, update, upsert=False):
            payload = dict(update.get("$set", {}))
            self.doc = payload
            return None

        async def insert_many(self, docs, ordered=False):
            _ = ordered
            self.docs.extend(list(docs))
            return None

        def find(self, _query, _projection=None):
            return self._Cursor(self.docs)

    def __getitem__(self, _name: str):
        return self._Coll()


class _PrefsCollection:
    def __init__(self):
        self.doc = None

    async def find_one(self, query, _projection=None):
        if self.doc and self.doc.get("user_id") == query.get("user_id"):
            return self.doc
        return None

    async def update_one(self, query, update, upsert=False):
        payload = dict(update.get("$set", {}))
        payload["user_id"] = query.get("user_id")
        self.doc = payload
        return None


class _DecisionTestDB:
    def __init__(self):
        self.prefs = _PrefsCollection()
        self.weights = _FakeDB._Coll()
        self.delivery = _FakeDB._Coll()

    def __getitem__(self, name: str):
        if name == "decision_alert_preferences":
            return self.prefs
        if name == "decision_adaptive_weights":
            return self.weights
        if name == "decision_alert_delivery_log":
            return self.delivery
        return {}


@pytest.mark.asyncio
async def test_recommend_contract_happy_path_persists_history():
    svc = DecisionEngineService(_FakeDB())

    async def _predict(**_kwargs):
        return {
            "status": "predicted",
            "prediction": "bullish",
            "confidence": 0.82,
            "source": "ml",
        }

    async def _risk(**_kwargs):
        return {
            "status": "completed",
            "risk_score": 32.0,
            "risk_level": "moderate",
            "drawdown": {"breach": False, "drawdown_pct": 2.1},
            "allocation": {"target_exposure_pct": 20.0},
            "stop_loss": {
                "stop_loss_price": 59000.0,
                "take_profit_price": 64000.0,
            },
        }

    saved_docs: list[dict] = []

    async def _save(doc: dict):
        saved_docs.append(doc)
        return "mock_id"

    svc.prediction_orchestrator.predict = _predict
    svc.risk_orchestrator.evaluate = _risk
    svc.history_repo.create_entry = _save

    body = DecisionRecommendRequest(
        symbol="BTC/USDT",
        timeframe="1h",
        portfolio_value=10000.0,
        current_exposure_pct=10.0,
    )

    result = await svc.recommend(user_id="u1", body=body)

    assert result["status"] == "recommended"
    rec = result["recommendation"]
    assert rec["action"] == "buy"
    assert 0.0 <= rec["confidence"] <= 1.0
    assert rec["symbol"] == "BTC/USDT"
    assert rec["timeframe"] == "1h"
    assert isinstance(rec["reasons"], list) and len(rec["reasons"]) >= 2
    assert rec["risk_gate"]["status"] in ("pass", "adjusted", "blocked")

    assert len(saved_docs) == 1
    assert saved_docs[0]["user_id"] == "u1"
    assert saved_docs[0]["recommendation"]["signal_id"] == rec["signal_id"]


@pytest.mark.asyncio
async def test_recommend_contract_blocked_risk_gate_forces_wait():
    svc = DecisionEngineService(_FakeDB())

    async def _predict(**_kwargs):
        return {
            "status": "predicted",
            "prediction": "bullish",
            "confidence": 0.95,
            "source": "ml",
        }

    async def _risk(**_kwargs):
        return {
            "status": "completed",
            "risk_score": 95.0,
            "risk_level": "extreme",
            "drawdown": {"breach": True, "drawdown_pct": 14.2},
            "allocation": {"target_exposure_pct": 22.0},
            "stop_loss": {"stop_loss_price": 58000.0, "take_profit_price": 65000.0},
        }

    async def _save(_doc: dict):
        return "mock_id"

    svc.prediction_orchestrator.predict = _predict
    svc.risk_orchestrator.evaluate = _risk
    svc.history_repo.create_entry = _save

    result = await svc.recommend(
        user_id="u1",
        body=DecisionRecommendRequest(symbol="BTC/USDT", timeframe="1h"),
    )

    rec = result["recommendation"]
    assert rec["action"] == "wait"
    assert rec["position_size_pct"] == 0.0
    assert rec["stop_loss"] is None
    assert rec["take_profit"] is None
    assert rec["risk_gate"]["status"] == "blocked"
    assert len(rec["risk_gate"]["blocked_reasons"]) >= 1


@pytest.mark.asyncio
async def test_recommend_contract_adjusted_risk_gate_can_force_wait():
    svc = DecisionEngineService(_FakeDB())

    async def _predict(**_kwargs):
        return {
            "status": "predicted",
            "prediction": "bullish",
            "confidence": 0.56,
            "source": "ml",
        }

    async def _risk(**_kwargs):
        return {
            "status": "completed",
            "risk_score": 69.0,
            "risk_level": "high",
            "drawdown": {"breach": False, "drawdown_pct": 3.2},
            "allocation": {"target_exposure_pct": 28.0},
            "stop_loss": {"stop_loss_price": 57500.0, "take_profit_price": 64500.0},
        }

    async def _save(_doc: dict):
        return "mock_id"

    svc.prediction_orchestrator.predict = _predict
    svc.risk_orchestrator.evaluate = _risk
    svc.history_repo.create_entry = _save

    # High risk score lowers blended confidence below 0.5 -> adjusted forced wait.
    result = await svc.recommend(
        user_id="u1",
        body=DecisionRecommendRequest(
            symbol="BTC/USDT",
            timeframe="1h",
            current_exposure_pct=22.0,
            max_exposure_pct=25.0,
        ),
    )

    rec = result["recommendation"]
    assert rec["risk_gate"]["status"] == "adjusted"
    assert rec["risk_gate"]["adjusted_fields"].get("forced_action") == "wait"
    assert rec["action"] == "wait"
    assert rec["position_size_pct"] == 0.0


@pytest.mark.asyncio
async def test_record_outcome_updates_existing_decision():
    svc = DecisionEngineService(_DecisionTestDB())

    async def _get_by_signal_id(signal_id: str, user_id: str):
        assert signal_id == "sig_123"
        assert user_id == "u1"
        return {
            "user_id": "u1",
            "recommendation": {"signal_id": "sig_123"},
            "outcome": "pending",
        }

    async def _update_outcome(**kwargs):
        assert kwargs["signal_id"] == "sig_123"
        assert kwargs["user_id"] == "u1"
        assert kwargs["outcome"] == "profit"
        assert kwargs["user_action"] == "accepted"
        return 1

    async def _find_many(_query: dict, **_kwargs):
        return [
            {
                "outcome": "profit",
                "created_at": "2026-03-28T00:00:00Z",
                "recommendation": {
                    "signal_id": "sig_123",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "confidence": 0.8,
                    "reasons": ["Prediction=bullish (source=ml, confidence=0.80)"],
                },
            }
            for _ in range(10)
        ]

    svc.history_repo.get_by_signal_id = _get_by_signal_id
    svc.history_repo.update_outcome = _update_outcome
    svc.history_repo.find_many = _find_many

    result = await svc.record_outcome(
        user_id="u1",
        decision_id="sig_123",
        payload=DecisionOutcomeUpdateRequest(outcome="profit", user_action="accepted"),
    )

    assert result["status"] == "updated"
    assert result["decision_id"] == "sig_123"
    assert result["recalibration"]["status"] in ("ok", "insufficient_data")


@pytest.mark.asyncio
async def test_signal_quality_report_groups_by_signal_type():
    svc = DecisionEngineService(_FakeDB())

    async def _quality_rows(**_kwargs):
        return [
            {
                "_id": "buy",
                "total": 5,
                "closed": 4,
                "pending": 1,
                "wins": 3,
                "losses": 1,
                "neutral": 0,
                "avg_confidence": 0.72,
                "avg_position_size_pct": 11.5,
            },
            {
                "_id": "sell",
                "total": 3,
                "closed": 2,
                "pending": 1,
                "wins": 1,
                "losses": 1,
                "neutral": 0,
                "avg_confidence": 0.63,
                "avg_position_size_pct": 8.4,
            },
        ]

    svc.history_repo.get_signal_quality_report = _quality_rows

    result = await svc.get_signal_quality_report(user_id="u1")

    assert result["status"] == "ok"
    report = result["report"]
    assert report["total_signals"] == 8
    assert report["closed_signals"] == 6
    assert report["wins"] == 4
    assert report["losses"] == 2
    assert len(report["buckets"]) == 2


@pytest.mark.asyncio
async def test_explainability_standard_contains_why_now_size_risk():
    svc = DecisionEngineService(_DecisionTestDB())

    async def _get_by_signal_id(signal_id: str, user_id: str):
        assert signal_id == "sig_dec_test"
        assert user_id == "u1"
        return {
            "recommendation": {
                "signal_id": "sig_dec_test",
                "symbol": "BTC/USDT",
                "timeframe": "1h",
                "action": "buy",
                "confidence": 0.78,
                "position_size_pct": 12.5,
                "reasons": [
                    "Prediction=bullish (source=ml, confidence=0.80)",
                    "Risk score=32.0/100 (moderate)",
                ],
                "risk_gate": {
                    "status": "pass",
                    "blocked_reasons": [],
                    "adjusted_fields": {},
                },
            }
        }

    svc.history_repo.get_by_signal_id = _get_by_signal_id

    result = await svc.get_explainability_standard(user_id="u1", decision_id="sig_dec_test")
    assert result["status"] == "ok"
    explainability = result["explainability"]
    assert "why_now" in explainability
    assert "why_size" in explainability
    assert "why_risk" in explainability
    assert "why_not_alternative" in explainability


@pytest.mark.asyncio
async def test_confidence_alert_preferences_and_alert_generation():
    svc = DecisionEngineService(_DecisionTestDB())

    async def _find_many(query: dict, **_kwargs):
        _ = query
        return [
            {
                "created_at": "2026-03-28T00:00:00Z",
                "updated_at": "2026-03-28T00:01:00Z",
                "recommendation": {
                    "signal_id": "sig_1",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "confidence": 0.81,
                },
            }
        ]

    svc.history_repo.find_many = _find_many

    updated = await svc.update_confidence_alert_preferences(
        user_id="u1",
        preferences=ConfidenceAlertPreferences(
            enabled=True,
            threshold=0.75,
            comparator="gte",
            include_wait=False,
            symbol=None,
            timeframe=None,
        ),
    )

    assert updated["status"] == "updated"

    prefs = await svc.get_confidence_alert_preferences(user_id="u1")
    assert prefs["status"] == "ok"
    assert prefs["preferences"]["threshold"] == 0.75

    alerts = await svc.get_confidence_alerts(user_id="u1", limit=10)
    assert alerts["status"] == "ok"
    assert alerts["count"] == 1
    assert alerts["items"][0]["decision_id"] == "sig_1"
    assert len(alerts["items"][0]["delivery"]) >= 1

    delivery_log = await svc.get_alert_delivery_log(user_id="u1", limit=20)
    assert delivery_log["status"] == "ok"


@pytest.mark.asyncio
async def test_adaptive_recalibration_and_pattern_dashboard():
    svc = DecisionEngineService(_DecisionTestDB())

    async def _find_many(query: dict, **_kwargs):
        _ = query
        return [
            {
                "created_at": "2026-03-28T00:00:00Z",
                "outcome": "profit",
                "recommendation": {
                    "signal_id": "sig_a1",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "buy",
                    "confidence": 0.78,
                    "reasons": [
                        "Prediction=bullish (source=ml, confidence=0.80)",
                        "Risk score=32.0/100 (moderate)",
                    ],
                },
            },
            {
                "created_at": "2026-03-28T00:05:00Z",
                "outcome": "loss",
                "recommendation": {
                    "signal_id": "sig_a2",
                    "symbol": "BTC/USDT",
                    "timeframe": "1h",
                    "action": "sell",
                    "confidence": 0.61,
                    "reasons": [
                        "Prediction=bearish (source=ml, confidence=0.60)",
                        "Risk score=75.0/100 (high)",
                    ],
                },
            },
        ] * 6

    svc.history_repo.find_many = _find_many

    recal = await svc.recalibrate_adaptive_weights(
        user_id="u1",
        symbol="BTC/USDT",
        timeframe="1h",
        lookback_days=30,
    )
    assert recal["status"] == "ok"
    assert recal["updated_profiles"] >= 1

    weights = await svc.get_adaptive_weights(user_id="u1", symbol="BTC/USDT", timeframe="1h")
    assert weights["status"] == "ok"
    assert 0.0 <= weights["weights"]["prediction_weight"] <= 1.0

    dashboard = await svc.get_what_worked_failed_dashboard(
        user_id="u1",
        days=30,
        symbol="BTC/USDT",
        timeframe="1h",
        limit=10,
    )
    assert dashboard["status"] == "ok"
    assert dashboard["summary"]["total_closed_signals"] >= 1
    assert "worked_patterns" in dashboard
    assert "failed_patterns" in dashboard


@pytest.mark.asyncio
async def test_confidence_calibration_and_drift_reports():
    svc = DecisionEngineService(_DecisionTestDB())

    async def _find_many(query: dict, **_kwargs):
        _ = query
        return [
            {
                "created_at": "2026-03-28T00:00:00Z",
                "outcome": "profit",
                "recommendation": {"confidence": 0.8, "symbol": "BTC/USDT", "timeframe": "1h"},
            },
            {
                "created_at": "2026-03-28T00:10:00Z",
                "outcome": "loss",
                "recommendation": {"confidence": 0.7, "symbol": "BTC/USDT", "timeframe": "1h"},
            },
            {
                "created_at": "2026-03-28T00:20:00Z",
                "outcome": "profit",
                "recommendation": {"confidence": 0.6, "symbol": "BTC/USDT", "timeframe": "1h"},
            },
            {
                "created_at": "2026-03-28T00:30:00Z",
                "outcome": "neutral",
                "recommendation": {"confidence": 0.5, "symbol": "BTC/USDT", "timeframe": "1h"},
            },
        ] * 6

    svc.history_repo.find_many = _find_many

    calibration = await svc.get_confidence_calibration_report(user_id="u1", days=30, bins=8)
    assert calibration["status"] == "ok"
    assert calibration["report"]["total_closed_signals"] >= 1
    assert len(calibration["report"]["bins"]) == 8

    drift = await svc.get_confidence_drift_monitor(user_id="u1", days=60, bins=8)
    assert drift["status"] == "ok"
    assert "monitor" in drift
    assert "baseline_report" in drift
    assert "recent_report" in drift

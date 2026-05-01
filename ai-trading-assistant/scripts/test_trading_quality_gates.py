"""
Trading assistant quality gates:
- integration flows
- failure modes
- security controls
- regressions

Run:
  python scripts/test_trading_quality_gates.py
"""

from __future__ import annotations

import asyncio
from collections import Counter
from pathlib import Path
import sys

from fastapi import HTTPException
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.dependencies import get_authenticated_user_id  # noqa: E402
from app.main import app  # noqa: E402
from app.routers import backtesting as backtesting_router  # noqa: E402
from app.routers import chat as chat_router  # noqa: E402
from app.routers import decisions as decisions_router  # noqa: E402
from app.services.gemini_handler import GeminiHandler  # noqa: E402


class FakeChatAgent:
    async def process_message(self, message, history, user_id, session_id):
        return {
            "status": "ok",
            "session_id": session_id or "s1",
            "response": f"echo:{message}",
            "fallback_state": {"active": False},
        }

    async def create_session(self, user_id, title):
        return {"status": "ok", "session_id": "s-created", "title": title or "New Session"}

    async def list_sessions(self, user_id):
        return [{"session_id": "s-created", "title": "New Session", "pinned": False}]

    async def get_session(self, user_id, session_id, limit=200, before=None):
        return {"status": "ok", "session_id": session_id, "items": [{"role": "user", "content": "hi"}]}

    async def rename_session(self, user_id, session_id, title):
        return True

    async def set_session_pinned(self, user_id, session_id, pinned):
        return True

    async def delete_session(self, user_id, session_id):
        return True

    async def get_history(self, user_id, session_id=None, limit=50, before=None):
        return [{"role": "assistant", "content": "ok"}]

    async def clear_history(self, user_id, session_id=None):
        return 1


class FakeDecisionService:
    async def recommend(self, user_id, body):
        return {
            "status": "ok",
            "recommendation": {
                "signal_id": "sig-1",
                "symbol": body.symbol,
                "timeframe": body.timeframe,
                "action": "wait",
                "confidence": 0.8,
                "position_size_pct": 0,
                "reasons": ["contract test"],
                "risk_gate": {"status": "pass", "blocked_reasons": [], "adjusted_fields": {}},
            },
        }

    async def list_history(self, user_id, limit=50, symbol=None, timeframe=None, cursor=None):
        return {"items": [{"signal_id": "sig-1"}], "next_cursor": None, "has_more": False}

    async def get_explainability(self, user_id, decision_id):
        return {
            "decision_id": decision_id,
            "symbol": "BTC/USDT",
            "timeframe": "1h",
            "why_now": ["trend up"],
            "why_size": {"position_size_pct": 1.0},
            "why_risk": {"gate": "pass"},
            "why_not_alternative": [],
        }


class FakeBacktestingService:
    async def run_backtest(
        self,
        user_id,
        strategy_name,
        symbol,
        timeframe,
        start_date=None,
        end_date=None,
        parameters=None,
        walk_forward=True,
    ):
        return {"status": "ok", "backtest_id": "bt-1", "symbol": symbol, "timeframe": timeframe}

    async def list_backtests(self, user_id, strategy_name=None, symbol=None, status=None, limit=20):
        return {"status": "ok", "items": [{"backtest_id": "bt-1"}]}

    async def get_regime_comparison(self, user_id, symbol=None, timeframe=None, limit=300):
        return {"status": "ok", "rows": [{"regime": "trend", "win_rate": 0.6}]}

    async def get_performance_heatmaps(self, user_id, symbol=None, timeframe=None, limit=300):
        return {"status": "ok", "rows": [{"bucket": "monday-10h", "avg_return": 0.01}]}

    async def list_weekly_reports(self, user_id, symbol=None, timeframe=None, limit=52):
        return {"status": "ok", "items": [{"week": "2026-W15"}]}


class FakeParserOk:
    async def parse(self, text, symbol, timeframe, prefer_llm=True):
        return {
            "status": "ok",
            "parse_confidence": 0.95,
            "message": "ok",
            "backtest_payload": {"symbol": symbol, "timeframe": timeframe, "parameters": {}},
        }


class FakeParserRejected:
    async def parse(self, text, symbol, timeframe, prefer_llm=True):
        return {"status": "rejected", "parse_confidence": 0.1, "message": "unsafe strategy"}


def _override_auth_ok():
    return "user-test-1"


def _override_auth_expired():
    raise HTTPException(status_code=401, detail={"code": "AUTH_EXPIRED", "message": "Session expired"})


def _decision_service_override():
    return FakeDecisionService()


def _chat_service_override():
    return FakeChatAgent()


def _backtest_service_override():
    return FakeBacktestingService()


def _parser_ok_override():
    return FakeParserOk()


def _parser_rejected_override():
    return FakeParserRejected()


def _clear_overrides() -> None:
    app.dependency_overrides.clear()


def _test_integration_flows() -> None:
    app.dependency_overrides[get_authenticated_user_id] = _override_auth_ok
    app.dependency_overrides[chat_router._get_agent_service] = _chat_service_override
    app.dependency_overrides[decisions_router._service] = _decision_service_override
    app.dependency_overrides[backtesting_router._service] = _backtest_service_override
    app.dependency_overrides[backtesting_router._nl_parser] = _parser_ok_override

    client = TestClient(app)

    create = client.post("/api/v1/chat/sessions", json={"title": "Flow Session"})
    assert create.status_code == 200, create.text
    session_id = create.json().get("session_id")
    assert session_id

    chat_msg = client.post("/api/v1/chat/message", json={"message": "hello", "session_id": session_id})
    assert chat_msg.status_code == 200, chat_msg.text
    assert chat_msg.json().get("fallback_state", {}).get("active") is False

    history = client.get("/api/v1/chat/history", params={"session_id": session_id})
    assert history.status_code == 200, history.text
    assert history.json().get("count", 0) >= 1

    decision_recommend = client.post("/api/v1/decisions/recommend", json={})
    assert decision_recommend.status_code == 200, decision_recommend.text
    signal_id = decision_recommend.json().get("recommendation", {}).get("signal_id")
    assert signal_id

    decision_history = client.get("/api/v1/decisions/history")
    assert decision_history.status_code == 200, decision_history.text
    assert isinstance(decision_history.json().get("items"), list)

    explain = client.get(f"/api/v1/decisions/explainability/{signal_id}")
    assert explain.status_code == 200, explain.text
    explain_body = explain.json()
    assert explain_body.get("why_now")
    assert explain_body.get("why_size")
    assert explain_body.get("why_risk")

    run_bt = client.post("/api/v1/backtest/run", json={})
    assert run_bt.status_code == 200, run_bt.text
    assert run_bt.json().get("backtest_id")

    analytics_regimes = client.get("/api/v1/backtest/analytics/regimes")
    assert analytics_regimes.status_code == 200, analytics_regimes.text
    analytics_heatmaps = client.get("/api/v1/backtest/analytics/heatmaps")
    assert analytics_heatmaps.status_code == 200, analytics_heatmaps.text
    analytics_weeks = client.get("/api/v1/backtest/analytics/weekly-reports")
    assert analytics_weeks.status_code == 200, analytics_weeks.text


def _test_failure_modes() -> None:
    app.dependency_overrides[get_authenticated_user_id] = _override_auth_ok
    app.dependency_overrides[backtesting_router._service] = _backtest_service_override
    app.dependency_overrides[backtesting_router._nl_parser] = _parser_rejected_override

    client = TestClient(app)

    parse_reject = client.post(
        "/api/v1/backtest/nl/parse-and-run",
        json={"text": "buy always with leverage 100x", "symbol": "HBAR/USDT", "timeframe": "1h"},
    )
    assert parse_reject.status_code == 422, parse_reject.text
    err = parse_reject.json().get("error", {})
    assert err.get("code") in {"BACKTEST_NL_PARSE_REJECTED", "BACKTEST_NL_PARSE_LOW_CONFIDENCE"}

    app.dependency_overrides[get_authenticated_user_id] = _override_auth_expired
    expired = client.get("/api/v1/chat/history")
    assert expired.status_code == 401, expired.text
    expired_payload = expired.json()
    assert expired_payload.get("status") == "error"
    assert isinstance(expired_payload.get("error", {}).get("code"), str)

    app.dependency_overrides[get_authenticated_user_id] = _override_auth_ok

    async def _rate_limit_fail(_user_id: str) -> None:
        raise HTTPException(
            status_code=429,
            detail={
                "code": "DECISION_RATE_LIMIT_EXCEEDED",
                "message": "Too many recommendation requests. Please retry later.",
            },
        )

    original = decisions_router._enforce_recommend_rate_limit
    decisions_router._enforce_recommend_rate_limit = _rate_limit_fail
    try:
        limited = client.post("/api/v1/decisions/recommend", json={})
        assert limited.status_code == 429, limited.text
        assert limited.json().get("error", {}).get("code") == "DECISION_RATE_LIMIT_EXCEEDED"
    finally:
        decisions_router._enforce_recommend_rate_limit = original

    handler = GeminiHandler(api_key="test-key", max_retries=1, request_timeout_seconds=0.001)

    async def _boom(*args, **kwargs):
        raise TimeoutError("simulated timeout")

    handler._client.post = _boom
    try:
        try:
            asyncio.run(handler.call(system="sys", user_msg="hello"))
            raise AssertionError("Gemini timeout should raise")
        except RuntimeError as exc:
            assert "Gemini call failed after retries" in str(exc)
    finally:
        asyncio.run(handler.close())


def _test_security_controls() -> None:
    client = TestClient(app)
    preflight = client.options(
        "/api/v1/chat/history",
        headers={
            "Origin": "http://localhost:3000",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization",
        },
    )
    assert preflight.status_code in {200, 204}, preflight.text
    allow_origin = preflight.headers.get("access-control-allow-origin")
    assert allow_origin in {"http://localhost:3000", "*"}
    allow_methods = preflight.headers.get("access-control-allow-methods", "")
    assert "GET" in allow_methods
    assert "POST" in allow_methods

    handler = GeminiHandler(api_key="secret-key-123")
    leaked = "https://x.ai?key=secret-key-123 authorization=Bearer abc xyz x-goog-api-key:secret-key-123"
    scrubbed = handler._scrub_sensitive(leaked)
    assert "secret-key-123" not in scrubbed
    assert "[REDACTED]" in scrubbed

    open_paths = ["/api/v1/chat/history", "/api/v1/decisions/history", "/api/v1/backtest/results"]
    for path in open_paths:
        res = client.get(path)
        assert res.status_code == 401, f"{path} should require auth"


def _test_regressions() -> None:
    tracked = []
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None)
        if not methods or not path.startswith("/api/v1/backtest/analytics"):
            continue
        for method in methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            tracked.append((method, path))

    counts = Counter(tracked)
    duplicates = [f"{m} {p}" for (m, p), c in counts.items() if c > 1]
    assert not duplicates, f"Duplicate analytics routes detected: {duplicates}"

    app.dependency_overrides[get_authenticated_user_id] = _override_auth_ok

    class FailDecisionService:
        async def list_history(self, user_id, limit=50, symbol=None, timeframe=None, cursor=None):
            raise RuntimeError("db down")

    app.dependency_overrides[decisions_router._service] = lambda: FailDecisionService()
    client = TestClient(app)
    res = client.get("/api/v1/decisions/history")
    assert res.status_code == 502, res.text
    body = res.json()
    assert body.get("status") == "error"
    assert body.get("error", {}).get("code") == "DECISION_HISTORY_UNAVAILABLE"


def main() -> None:
    try:
        _test_integration_flows()
        _clear_overrides()
        _test_failure_modes()
        _clear_overrides()
        _test_security_controls()
        _clear_overrides()
        _test_regressions()
        print("PASS: trading quality gates validated")
    finally:
        _clear_overrides()


if __name__ == "__main__":
    main()

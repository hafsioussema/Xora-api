"""
Contract checks for API route uniqueness and error envelopes.

Run:
  python scripts/test_route_contracts.py
"""

from collections import Counter
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from fastapi.testclient import TestClient  # noqa: E402
from app.main import app  # noqa: E402


def _assert_unique_routes() -> None:
    tracked = []
    for route in app.routes:
        path = getattr(route, "path", "")
        methods = getattr(route, "methods", None)
        if not methods or not path.startswith("/api/v1/backtest"):
            continue
        for method in methods:
            if method in {"HEAD", "OPTIONS"}:
                continue
            tracked.append((method, path))

    counts = Counter(tracked)
    duplicates = [f"{method} {path}" for (method, path), count in counts.items() if count > 1]
    assert not duplicates, f"Duplicate route registrations detected: {duplicates}"


def _assert_deterministic_analytics_handlers() -> None:
    expected = {
        ("GET", "/api/v1/backtest/analytics/heatmaps"): "get_performance_heatmaps",
        ("GET", "/api/v1/backtest/analytics/regimes"): "get_regime_comparison",
        ("GET", "/api/v1/backtest/analytics/weekly-reports"): "list_weekly_reports",
    }
    for (method, path), fn_name in expected.items():
        matches = []
        for route in app.routes:
            methods = getattr(route, "methods", set())
            if path == getattr(route, "path", "") and method in methods:
                endpoint = getattr(route, "endpoint", None)
                if endpoint is not None:
                    matches.append(endpoint.__name__)
        assert len(matches) == 1, f"{method} {path}: expected one handler, got {matches}"
        assert matches[0] == fn_name, f"{method} {path}: expected {fn_name}, got {matches[0]}"


def _assert_error_envelope_contract() -> None:
    client = TestClient(app)
    # Missing auth token should consistently produce standardized envelope.
    checks = [
        ("/api/v1/backtest/results", "BACKTEST"),
        ("/api/v1/chat/history", "CHAT"),
        ("/api/v1/decisions/history", "DECISION"),
    ]
    for path, label in checks:
        response = client.get(path)
        assert response.status_code == 401, f"{label}: expected 401, got {response.status_code}"
        payload = response.json()
        assert payload.get("status") == "error", f"{label}: missing status=error"
        error = payload.get("error") or {}
        assert isinstance(error, dict), f"{label}: error should be object"
        assert isinstance(error.get("code"), str) and error.get("code"), f"{label}: missing error.code"
        assert isinstance(error.get("message"), str) and error.get("message"), f"{label}: missing error.message"


def main() -> None:
    _assert_unique_routes()
    _assert_deterministic_analytics_handlers()
    _assert_error_envelope_contract()
    print("PASS: route contracts and error envelopes validated")


if __name__ == "__main__":
    main()

"""
API smoke tests for critical trading routes (ml, risk, backtest, strategies).

Usage:
  python scripts/smoke_api.py
  python scripts/smoke_api.py --base-url http://localhost:8001 --token <jwt>

Env vars:
  TA_API_BASE_URL (default: http://localhost:8001)
  TA_API_TOKEN (optional)
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from dataclasses import dataclass
from typing import Any

import httpx


DEFAULT_BASE_URL = "http://localhost:8001"
TIMEOUT_SECONDS = 20.0


@dataclass
class CheckResult:
    name: str
    ok: bool
    status_code: int
    note: str


def _headers(token: str | None) -> dict[str, str]:
    base = {"accept": "application/json"}
    if token:
        base["authorization"] = f"Bearer {token}"
    return base


def _is_auth_guard_ok(status_code: int, token: str | None) -> tuple[bool, str]:
    if token:
        return (200 <= status_code < 500), "authenticated request"
    if status_code == 401:
        return True, "protected route reachable (auth required)"
    return (200 <= status_code < 500), "route reachable"


def run_smoke(base_url: str, token: str | None) -> list[CheckResult]:
    checks: list[CheckResult] = []
    headers = _headers(token)

    routes: list[tuple[str, str]] = [
        ("ML latest prediction", "/api/v1/ml/predictions/HBAR%2FUSDT/latest?timeframe=1h"),
        ("Risk assessment", "/api/v1/risk/assessment/HBAR%2FUSDT?timeframe=1h"),
        ("Backtest results", "/api/v1/backtest/results?limit=5"),
        ("Strategies list", "/api/v1/strategies?limit=5"),
    ]

    with httpx.Client(base_url=base_url.rstrip("/"), timeout=TIMEOUT_SECONDS) as client:
        for name, path in routes:
            try:
                response = client.get(path, headers=headers)
                ok, note = _is_auth_guard_ok(response.status_code, token)
                checks.append(CheckResult(name=name, ok=ok, status_code=response.status_code, note=note))
            except Exception as exc:
                checks.append(CheckResult(name=name, ok=False, status_code=0, note=f"request failed: {exc}"))

        # One write-path smoke call for risk engine (safe deterministic payload)
        try:
            payload: dict[str, Any] = {
                "symbol": "HBAR/USDT",
                "timeframe": "1h",
                "portfolio_value": 10000,
                "current_exposure_pct": 10,
                "peak_portfolio_value": 10500,
                "current_portfolio_value": 10000,
                "risk_per_trade_pct": 2,
                "max_exposure_pct": 25,
                "max_drawdown_pct": 10,
            }
            response = client.post("/api/v1/risk/evaluate", headers={**headers, "content-type": "application/json"}, json=payload)
            ok, note = _is_auth_guard_ok(response.status_code, token)
            if response.status_code == 422:
                ok = False
                note = "validation failed for smoke payload"
            checks.append(CheckResult(name="Risk evaluate (POST)", ok=ok, status_code=response.status_code, note=note))
        except Exception as exc:
            checks.append(CheckResult(name="Risk evaluate (POST)", ok=False, status_code=0, note=f"request failed: {exc}"))

    return checks


def main() -> int:
    parser = argparse.ArgumentParser(description="Smoke test critical trading API routes")
    parser.add_argument("--base-url", default=os.getenv("TA_API_BASE_URL", DEFAULT_BASE_URL))
    parser.add_argument("--token", default=os.getenv("TA_API_TOKEN"))
    parser.add_argument("--json", action="store_true", help="Output JSON summary")
    args = parser.parse_args()

    checks = run_smoke(args.base_url, args.token)
    failed = [c for c in checks if not c.ok]

    if args.json:
        print(json.dumps([c.__dict__ for c in checks], indent=2))
    else:
        print(f"Smoke tests against {args.base_url}")
        for c in checks:
            marker = "PASS" if c.ok else "FAIL"
            print(f"[{marker}] {c.name:<26} status={c.status_code:<3} {c.note}")

    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())

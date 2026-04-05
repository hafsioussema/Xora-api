"""
Fixed Analytics P0 reference dataset for API/UI consistency checks.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class P0ReferenceKpis:
    win_rate: float
    max_drawdown_pct: float
    expectancy: float
    profit_factor: float


_P0_REFERENCE_EQUITY_CURVE = [
    {"timestamp": "2026-01-01T00:00:00Z", "equity": 10000.0, "drawdown_pct": 0.0},
    {"timestamp": "2026-01-02T00:00:00Z", "equity": 10120.0, "drawdown_pct": 0.0},
    {"timestamp": "2026-01-03T00:00:00Z", "equity": 9950.0, "drawdown_pct": 1.6798},
    {"timestamp": "2026-01-04T00:00:00Z", "equity": 10340.0, "drawdown_pct": 0.0},
    {"timestamp": "2026-01-05T00:00:00Z", "equity": 10200.0, "drawdown_pct": 1.3539},
    {"timestamp": "2026-01-06T00:00:00Z", "equity": 10610.0, "drawdown_pct": 0.0},
    {"timestamp": "2026-01-07T00:00:00Z", "equity": 10780.0, "drawdown_pct": 0.0},
]

_P0_REFERENCE_KPIS = P0ReferenceKpis(
    win_rate=0.5714,
    max_drawdown_pct=1.6798,
    expectancy=0.8421,
    profit_factor=1.74,
)


def _build_validation_signature(kpis: P0ReferenceKpis, equity_curve: list[dict]) -> str:
    """Build a deterministic signature used by API and UI consistency checks."""
    last_equity = float(equity_curve[-1]["equity"]) if equity_curve else 0.0
    min_drawdown = min((float(point.get("drawdown_pct", 0.0)) for point in equity_curve), default=0.0)
    return (
        f"wr={kpis.win_rate:.4f}|"
        f"mdd={kpis.max_drawdown_pct:.4f}|"
        f"exp={kpis.expectancy:.4f}|"
        f"pf={kpis.profit_factor:.4f}|"
        f"points={len(equity_curve)}|"
        f"last={last_equity:.2f}|"
        f"min_dd={min_drawdown:.4f}"
    )


def build_p0_reference_dataset() -> dict:
    """Return the immutable Analytics P0 reference dataset for validation."""
    kpis = {
        "win_rate": _P0_REFERENCE_KPIS.win_rate,
        "max_drawdown_pct": _P0_REFERENCE_KPIS.max_drawdown_pct,
        "expectancy": _P0_REFERENCE_KPIS.expectancy,
        "profit_factor": _P0_REFERENCE_KPIS.profit_factor,
    }
    equity_curve = [dict(point) for point in _P0_REFERENCE_EQUITY_CURVE]
    return {
        "dataset_id": "analytics_p0_reference_v1",
        "schema_version": "1.0",
        "fixed_dataset": True,
        "kpis": kpis,
        "equity_curve": equity_curve,
        "validation_signature": _build_validation_signature(_P0_REFERENCE_KPIS, equity_curve),
    }

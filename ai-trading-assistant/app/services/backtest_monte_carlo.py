"""
Monte Carlo Simulation for Backtest
─────────────────────────────────────────────────────────────
Randomises the trade sequence N times to estimate the
distribution of possible outcomes.

Pure function — no I/O, no DB, deterministic given a seed.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, field


@dataclass
class MonteCarloResult:
    n_simulations: int
    initial_capital: float

    # Per-simulation final returns (%), length == n_simulations
    final_returns_pct: list[float] = field(default_factory=list)

    # Per-simulation max drawdowns (%), length == n_simulations
    max_drawdowns_pct: list[float] = field(default_factory=list)

    # Percentile equity curves: {p5, p25, p50, p75, p95}
    # Each value is a list[float] of equity values (same length as n_steps)
    percentile_curves: dict[str, list[float]] = field(default_factory=dict)

    # Summary statistics
    median_return_pct: float = 0.0
    median_max_drawdown_pct: float = 0.0
    worst_case_return_pct: float = 0.0          # 5th percentile
    best_case_return_pct: float = 0.0           # 95th percentile
    worst_case_max_drawdown_pct: float = 0.0    # 95th percentile drawdown
    prob_profit: float = 0.0                     # % of sims with positive return
    prob_ruin: float = 0.0                       # % of sims with drawdown > 50%


def _simulate_one(
    pnl_sequence: list[float],
    initial_capital: float,
    rng: random.Random,
) -> tuple[float, float, list[float]]:
    """
    Simulate a single randomised trade sequence.

    Returns: (final_return_pct, max_drawdown_pct, equity_curve)
    """
    shuffled = pnl_sequence[:]
    rng.shuffle(shuffled)

    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    curve: list[float] = [equity]

    for pnl_pct in shuffled:
        equity = equity * (1 + pnl_pct / 100.0)
        equity = max(0.0, equity)  # floor at 0 — can't lose more than you have

        if equity > peak:
            peak = equity

        dd = ((peak - equity) / peak * 100) if peak > 0 else 0.0
        if dd > max_dd:
            max_dd = dd

        curve.append(round(equity, 2))

    final_return_pct = ((equity - initial_capital) / initial_capital * 100) if initial_capital > 0 else 0.0
    return round(final_return_pct, 4), round(max_dd, 4), curve


def _percentile(values: list[float], p: float) -> float:
    """Linear interpolation percentile."""
    if not values:
        return 0.0
    sorted_v = sorted(values)
    idx = (p / 100.0) * (len(sorted_v) - 1)
    lower = int(idx)
    upper = min(lower + 1, len(sorted_v) - 1)
    frac = idx - lower
    return round(sorted_v[lower] * (1 - frac) + sorted_v[upper] * frac, 4)


def _build_percentile_curve(
    all_curves: list[list[float]],
    p: int,
) -> list[float]:
    """
    For each time step, compute the p-th percentile across all simulations.
    Handles variable-length curves by padding with last value.
    """
    if not all_curves:
        return []
    max_len = max(len(c) for c in all_curves)
    result: list[float] = []
    for step in range(max_len):
        step_values = [
            c[step] if step < len(c) else c[-1]
            for c in all_curves
        ]
        result.append(_percentile(step_values, p))
    return result


def run_monte_carlo(
    trades: list[dict],
    n_simulations: int = 1000,
    initial_capital: float = 10_000.0,
    seed: int | None = None,
) -> MonteCarloResult:
    """
    Run Monte Carlo simulation on a list of trade records.

    Parameters:
        trades        : list of trade dicts with 'pnl_pct' key
        n_simulations : number of random permutations (100-5000)
        initial_capital : starting portfolio value in quote currency
        seed          : optional RNG seed for reproducibility

    Returns:
        MonteCarloResult with percentile curves and summary statistics.
    """
    n_simulations = max(100, min(5000, int(n_simulations)))
    initial_capital = max(1.0, float(initial_capital))

    pnl_sequence = [
        float(t.get("pnl_pct") or 0.0)
        for t in trades
        if t.get("pnl_pct") is not None
    ]

    if not pnl_sequence:
        return MonteCarloResult(
            n_simulations=n_simulations,
            initial_capital=initial_capital,
        )

    rng = random.Random(seed)

    all_returns: list[float] = []
    all_drawdowns: list[float] = []
    all_curves: list[list[float]] = []

    for _ in range(n_simulations):
        ret, dd, curve = _simulate_one(pnl_sequence, initial_capital, rng)
        all_returns.append(ret)
        all_drawdowns.append(dd)
        all_curves.append(curve)

    # Percentile equity curves (sampled at each step)
    percentile_labels = [5, 25, 50, 75, 95]
    percentile_curves: dict[str, list[float]] = {}
    for p in percentile_labels:
        percentile_curves[f"p{p}"] = _build_percentile_curve(all_curves, p)

    prob_profit = sum(1 for r in all_returns if r > 0) / n_simulations
    prob_ruin   = sum(1 for d in all_drawdowns if d > 50) / n_simulations

    return MonteCarloResult(
        n_simulations=n_simulations,
        initial_capital=initial_capital,
        final_returns_pct=sorted(all_returns),
        max_drawdowns_pct=sorted(all_drawdowns),
        percentile_curves=percentile_curves,
        median_return_pct=_percentile(all_returns, 50),
        median_max_drawdown_pct=_percentile(all_drawdowns, 50),
        worst_case_return_pct=_percentile(all_returns, 5),
        best_case_return_pct=_percentile(all_returns, 95),
        worst_case_max_drawdown_pct=_percentile(all_drawdowns, 95),
        prob_profit=round(prob_profit, 4),
        prob_ruin=round(prob_ruin, 4),
    )

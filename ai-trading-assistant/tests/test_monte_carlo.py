"""
Unit tests for Monte Carlo backtest simulation.
Pure functions — no DB, no I/O, fully deterministic with seed.
"""
import pytest
from app.services.backtest_monte_carlo import run_monte_carlo, MonteCarloResult


# ─────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────

def _make_trades(pnl_values: list[float]) -> list[dict]:
    """Build minimal trade dicts from a flat list of pnl_pct values."""
    return [{"pnl_pct": p, "entry_time": "2024-01-01T00:00:00", "direction": "long"} for p in pnl_values]


# ─────────────────────────────────────────────────────────────
#  Basic Sanity
# ─────────────────────────────────────────────────────────────

class TestMonteCarloBasic:
    def test_returns_monte_carlo_result(self):
        trades = _make_trades([1.0, -0.5, 2.0, -1.0, 0.5])
        result = run_monte_carlo(trades, n_simulations=100, initial_capital=10_000, seed=42)
        assert isinstance(result, MonteCarloResult)

    def test_percentile_keys_present(self):
        trades = _make_trades([1.0, -0.5, 2.0, -1.0, 0.5])
        result = run_monte_carlo(trades, n_simulations=100, seed=42)
        for key in ("p5", "p25", "p50", "p75", "p95"):
            assert key in result.percentile_curves, f"Missing percentile key: {key}"

    def test_percentile_curve_length_equals_n_steps_plus_one(self):
        n_trades = 6
        trades = _make_trades([1.0] * n_trades)
        result = run_monte_carlo(trades, n_simulations=100, seed=42)
        # Each curve should have n_trades + 1 points (initial + one per trade)
        for key, curve in result.percentile_curves.items():
            assert len(curve) == n_trades + 1, f"Curve {key} has wrong length"

    def test_n_simulations_clamped_to_bounds(self):
        trades = _make_trades([0.5, -0.5])
        assert run_monte_carlo(trades, n_simulations=50,  seed=1).n_simulations == 100   # floor
        assert run_monte_carlo(trades, n_simulations=9999, seed=1).n_simulations == 5000  # ceiling

    def test_summary_fields_present(self):
        trades = _make_trades([1.0, -0.5, 2.0])
        result = run_monte_carlo(trades, n_simulations=100, seed=42)
        assert hasattr(result, "median_return_pct")
        assert hasattr(result, "median_max_drawdown_pct")
        assert hasattr(result, "worst_case_return_pct")
        assert hasattr(result, "best_case_return_pct")
        assert hasattr(result, "worst_case_max_drawdown_pct")
        assert hasattr(result, "prob_profit")
        assert hasattr(result, "prob_ruin")


# ─────────────────────────────────────────────────────────────
#  Determinism with Seed
# ─────────────────────────────────────────────────────────────

class TestDeterminism:
    def test_same_seed_same_result(self):
        trades = _make_trades([2.0, -1.0, 1.5, -0.5, 3.0, -2.0])
        r1 = run_monte_carlo(trades, n_simulations=200, seed=7)
        r2 = run_monte_carlo(trades, n_simulations=200, seed=7)
        assert r1.median_return_pct == r2.median_return_pct
        assert r1.prob_profit == r2.prob_profit
        assert r1.percentile_curves["p50"] == r2.percentile_curves["p50"]

    def test_different_seeds_different_results(self):
        trades = _make_trades([2.0, -1.0, 1.5, -0.5, 3.0, -2.0, 0.5, -0.3])
        r1 = run_monte_carlo(trades, n_simulations=200, seed=1)
        r2 = run_monte_carlo(trades, n_simulations=200, seed=999)
        # Unlikely to be identical with different seeds
        assert r1.median_return_pct != r2.median_return_pct or r1.prob_profit != r2.prob_profit


# ─────────────────────────────────────────────────────────────
#  Constant PnL → All Percentiles Equal
# ─────────────────────────────────────────────────────────────

class TestConstantPnl:
    def test_all_positive_constant_pnl(self):
        """All trades +1% → all permutations identical → all percentiles equal."""
        trades = _make_trades([1.0] * 10)
        result = run_monte_carlo(trades, n_simulations=100, seed=42)
        # median and best/worst should be equal (all permutations identical)
        assert abs(result.median_return_pct - result.worst_case_return_pct) < 1e-6
        assert abs(result.median_return_pct - result.best_case_return_pct) < 1e-6

    def test_all_negative_prob_profit_zero(self):
        """All trades -1% → profit probability should be 0."""
        trades = _make_trades([-1.0] * 10)
        result = run_monte_carlo(trades, n_simulations=100, seed=42)
        assert result.prob_profit == 0.0
        assert result.median_return_pct < 0

    def test_all_positive_prob_profit_one(self):
        """All trades +1% → profit probability should be 1."""
        trades = _make_trades([1.0] * 10)
        result = run_monte_carlo(trades, n_simulations=100, seed=42)
        assert result.prob_profit == 1.0


# ─────────────────────────────────────────────────────────────
#  Ordering Invariants
# ─────────────────────────────────────────────────────────────

class TestPercentileOrdering:
    def test_percentiles_ordered_correctly(self):
        """p5 <= p25 <= p50 <= p75 <= p95 at the final step."""
        trades = _make_trades([3.0, -2.0, 1.5, -1.0, 2.5, -0.5, 0.5, -1.5, 4.0, -3.0])
        result = run_monte_carlo(trades, n_simulations=500, seed=42)
        curves = result.percentile_curves
        final = {k: v[-1] for k, v in curves.items()}
        assert final["p5"]  <= final["p25"] + 1e-9, "p5 > p25"
        assert final["p25"] <= final["p50"] + 1e-9, "p25 > p50"
        assert final["p50"] <= final["p75"] + 1e-9, "p50 > p75"
        assert final["p75"] <= final["p95"] + 1e-9, "p75 > p95"

    def test_worst_case_return_leq_median(self):
        trades = _make_trades([1.0, -0.5, 2.5, -1.5, 0.8])
        result = run_monte_carlo(trades, n_simulations=200, seed=42)
        assert result.worst_case_return_pct <= result.median_return_pct + 1e-9

    def test_best_case_return_geq_median(self):
        trades = _make_trades([1.0, -0.5, 2.5, -1.5, 0.8])
        result = run_monte_carlo(trades, n_simulations=200, seed=42)
        assert result.best_case_return_pct >= result.median_return_pct - 1e-9


# ─────────────────────────────────────────────────────────────
#  Edge Cases
# ─────────────────────────────────────────────────────────────

class TestEdgeCases:
    def test_empty_trades_returns_empty_result(self):
        result = run_monte_carlo([], n_simulations=100, seed=42)
        assert result.n_simulations == 100
        assert result.median_return_pct == 0.0
        assert result.percentile_curves == {}

    def test_single_trade(self):
        result = run_monte_carlo(_make_trades([5.0]), n_simulations=100, seed=42)
        assert result.percentile_curves["p50"][-1] > 10000  # started at 10k, grew

    def test_initial_capital_applied(self):
        """Final equity on all-positive sequence should scale with initial capital."""
        trades = _make_trades([10.0] * 3)
        r_small = run_monte_carlo(trades, n_simulations=100, initial_capital=1000, seed=42)
        r_large = run_monte_carlo(trades, n_simulations=100, initial_capital=100000, seed=42)
        # Larger capital → proportional final equity
        assert r_large.percentile_curves["p50"][-1] > r_small.percentile_curves["p50"][-1] * 50

    def test_trades_missing_pnl_skipped(self):
        trades = [
            {"entry_time": "2024-01-01", "direction": "long"},  # no pnl_pct
            {"pnl_pct": 2.0, "direction": "long"},
        ]
        result = run_monte_carlo(trades, n_simulations=100, seed=42)
        # Should still work — the missing trade is filtered
        assert result.n_simulations == 100

    def test_min_n_simulations_boundary(self):
        result = run_monte_carlo(_make_trades([1.0, -1.0]), n_simulations=100, seed=42)
        assert result.n_simulations == 100

    def test_max_n_simulations_boundary(self):
        result = run_monte_carlo(_make_trades([1.0, -1.0]), n_simulations=5000, seed=42)
        assert result.n_simulations == 5000

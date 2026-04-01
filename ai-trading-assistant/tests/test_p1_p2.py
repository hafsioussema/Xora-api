"""
Unit tests for P1/P2 modules:
  - CostModel (dynamic spread/slippage)
  - Reliability Score (composite 0-100)
"""
import pytest

from app.services.backtest_costs import CostModel, AssetCostProfile
from app.services.backtest_reliability import compute_reliability_score


# ─────────────────────────────────────────────────────────────
#  CostModel Tests
# ─────────────────────────────────────────────────────────────

class TestCostModel:
    def test_known_symbol_returns_profile(self):
        model = CostModel()
        costs = model.get_costs("BTC/USDT", "1h")
        assert costs["spread_bps"] > 0
        assert costs["slippage_bps"] > 0
        assert costs["fee_bps"] == 10.0
        assert costs["liquidity_tier"] == 1

    def test_unknown_symbol_uses_default(self):
        model = CostModel()
        costs = model.get_costs("UNKNOWN/USDT", "1h")
        assert costs["spread_bps"] > 0
        assert costs["liquidity_tier"] == 3  # default tier

    def test_shorter_timeframe_higher_costs(self):
        model = CostModel()
        costs_1m = model.get_costs("BTC/USDT", "1m")
        costs_1d = model.get_costs("BTC/USDT", "1d")
        # 1m should have higher spread due to timeframe multiplier
        assert costs_1m["spread_bps"] > costs_1d["spread_bps"]

    def test_higher_volatility_increases_costs(self):
        model = CostModel()
        costs_normal = model.get_costs("ETH/USDT", "1h", volatility_factor=1.0)
        costs_volatile = model.get_costs("ETH/USDT", "1h", volatility_factor=3.0)
        assert costs_volatile["slippage_bps"] > costs_normal["slippage_bps"]

    def test_total_cost_is_sum(self):
        model = CostModel()
        costs = model.get_costs("SOL/USDT", "4h")
        expected_total = costs["spread_bps"] + costs["slippage_bps"] + costs["fee_bps"]
        assert costs["total_cost_bps"] == round(expected_total, 2)

    def test_hbar_has_higher_costs_than_btc(self):
        model = CostModel()
        btc = model.get_costs("BTC/USDT", "1h")
        hbar = model.get_costs("HBAR/USDT", "1h")
        assert hbar["spread_bps"] > btc["spread_bps"]
        assert hbar["slippage_bps"] > btc["slippage_bps"]

    def test_custom_profile_overrides(self):
        custom = {"TEST/USDT": AssetCostProfile("TEST/USDT", 1.0, 0.5, 1, 1.0)}
        model = CostModel(custom_profiles=custom)
        costs = model.get_costs("TEST/USDT", "1h")
        assert costs["liquidity_tier"] == 1
        assert costs["spread_bps"] < 5.0  # very low custom costs

    def test_estimate_volatility_factor(self):
        model = CostModel()
        # Simulate bars with various ranges
        prices = [
            {"high": 105, "low": 95, "close": 100} for _ in range(20)
        ]
        vol = model.estimate_volatility_factor(prices)
        assert 0.5 <= vol <= 5.0  # clamped range

    def test_estimate_volatility_too_few_bars(self):
        model = CostModel()
        vol = model.estimate_volatility_factor([{"high": 100, "low": 99, "close": 100}])
        assert vol == 1.0

    def test_list_supported_symbols(self):
        symbols = CostModel.list_supported_symbols()
        assert "BTC/USDT" in symbols
        assert "HBAR/USDT" in symbols
        assert len(symbols) >= 10


# ─────────────────────────────────────────────────────────────
#  Reliability Score Tests
# ─────────────────────────────────────────────────────────────

class TestReliabilityScore:
    def test_basic_score_structure(self):
        metrics = {"total_trades": 50, "sharpe_ratio": 1.5, "total_return_pct": 12.0}
        result = compute_reliability_score(metrics)
        assert "score" in result
        assert "grade" in result
        assert "components" in result
        assert "interpretation" in result
        assert 0 <= result["score"] <= 100

    def test_high_trades_gets_high_freq_score(self):
        metrics = {"total_trades": 200}
        result = compute_reliability_score(metrics)
        freq = result["components"]["trade_frequency"]
        assert freq["score"] == 25.0

    def test_zero_trades_gets_zero_freq_score(self):
        metrics = {"total_trades": 0}
        result = compute_reliability_score(metrics)
        freq = result["components"]["trade_frequency"]
        assert freq["score"] == 0.0

    def test_oos_data_improves_score(self):
        metrics = {"total_trades": 50, "sharpe_ratio": 1.5, "total_return_pct": 10.0}
        # Similar OOS → high OOS score
        oos = {"sharpe_ratio": 1.4, "total_return_pct": 9.5}
        with_oos = compute_reliability_score(metrics, oos_metrics=oos)
        without_oos = compute_reliability_score(metrics)
        assert with_oos["score"] > without_oos["score"]

    def test_cost_sensitivity_data_improves_score(self):
        metrics = {"total_trades": 50, "sharpe_ratio": 1.5, "total_return_pct": 10.0}
        cost_stress = {
            "runs": [
                {"metrics": {"sharpe_ratio": 1.5, "total_return_pct": 10.0}},
                {"metrics": {"sharpe_ratio": 1.4, "total_return_pct": 9.0}},
                {"metrics": {"sharpe_ratio": 1.3, "total_return_pct": 8.0}},
            ]
        }
        with_costs = compute_reliability_score(metrics, cost_sensitivity=cost_stress)
        without_costs = compute_reliability_score(metrics)
        assert with_costs["score"] > without_costs["score"]

    def test_grade_a_for_perfect_score(self):
        metrics = {
            "total_trades": 200,
            "sharpe_ratio": 2.0,
            "total_return_pct": 50.0,
            "per_fold_results": [
                {"win_rate": 0.6, "total_return_pct": 10.0},
                {"win_rate": 0.58, "total_return_pct": 9.5},
                {"win_rate": 0.62, "total_return_pct": 10.5},
                {"win_rate": 0.59, "total_return_pct": 9.8},
            ],
        }
        oos = {"sharpe_ratio": 1.9, "total_return_pct": 48.0}
        cost_stress = {
            "runs": [
                {"metrics": {"sharpe_ratio": 2.0, "total_return_pct": 50.0}},
                {"metrics": {"sharpe_ratio": 1.95, "total_return_pct": 49.0}},
                {"metrics": {"sharpe_ratio": 1.9, "total_return_pct": 48.0}},
            ]
        }
        result = compute_reliability_score(metrics, cost_sensitivity=cost_stress, oos_metrics=oos)
        assert result["grade"] in ("A", "B")
        assert result["score"] >= 70

    def test_grade_f_for_empty_data(self):
        metrics = {"total_trades": 0}
        result = compute_reliability_score(metrics)
        assert result["grade"] in ("F", "D")
        assert result["score"] < 30

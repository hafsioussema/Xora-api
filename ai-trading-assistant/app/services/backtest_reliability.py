"""
Backtest Reliability Score
─────────────────────────────────────────────────────────────
Composite score (0-100) measuring how trustworthy a backtest
result is, based on:
  • OOS degradation (IS vs OOS metric delta)
  • Cost sensitivity (PnL variance across fee multipliers)
  • Trade frequency (too few trades = unreliable)
  • Multi-period stability (fold-to-fold variance)
"""
from __future__ import annotations

import math


def compute_reliability_score(
    metrics: dict,
    cost_sensitivity: dict | None = None,
    oos_metrics: dict | None = None,
) -> dict:
    """
    Compute composite reliability score (0-100).

    Parameters:
        metrics: Main backtest metrics dict
        cost_sensitivity: Result from run_cost_stress_test()
        oos_metrics: Out-of-sample metrics dict

    Returns:
        {
            "score": int (0-100),
            "grade": str (A/B/C/D/F),
            "components": { ... detailed scores ... },
            "interpretation": str
        }
    """
    components: dict[str, dict] = {}

    # ── 1. Trade Frequency Score (0-25) ──────────────────────
    total_trades = metrics.get("total_trades", 0)
    if total_trades >= 100:
        freq_score = 25.0
    elif total_trades >= 50:
        freq_score = 20.0
    elif total_trades >= 30:
        freq_score = 15.0
    elif total_trades >= 10:
        freq_score = 10.0
    elif total_trades >= 5:
        freq_score = 5.0
    else:
        freq_score = 0.0

    components["trade_frequency"] = {
        "score": freq_score,
        "max": 25,
        "total_trades": total_trades,
        "note": "≥100 trades for max score",
    }

    # ── 2. OOS Degradation Score (0-25) ──────────────────────
    if oos_metrics:
        is_sharpe = metrics.get("sharpe_ratio", 0.0)
        oos_sharpe = oos_metrics.get("sharpe_ratio", 0.0)

        is_return = metrics.get("total_return_pct", 0.0)
        oos_return = oos_metrics.get("total_return_pct", 0.0)

        # Sharpe degradation
        if is_sharpe != 0:
            sharpe_degradation = abs(is_sharpe - oos_sharpe) / max(abs(is_sharpe), 0.01)
        else:
            sharpe_degradation = 1.0 if oos_sharpe == 0 else 0.5

        # Return degradation
        if is_return != 0:
            return_degradation = abs(is_return - oos_return) / max(abs(is_return), 0.01)
        else:
            return_degradation = 1.0 if oos_return == 0 else 0.5

        avg_degradation = (sharpe_degradation + return_degradation) / 2

        if avg_degradation <= 0.1:
            oos_score = 25.0
        elif avg_degradation <= 0.25:
            oos_score = 20.0
        elif avg_degradation <= 0.5:
            oos_score = 15.0
        elif avg_degradation <= 0.75:
            oos_score = 10.0
        else:
            oos_score = 5.0

        components["oos_degradation"] = {
            "score": oos_score,
            "max": 25,
            "sharpe_degradation_pct": round(sharpe_degradation * 100, 1),
            "return_degradation_pct": round(return_degradation * 100, 1),
            "note": f"IS Sharpe={is_sharpe:.2f} → OOS Sharpe={oos_sharpe:.2f}",
        }
    else:
        oos_score = 0.0
        components["oos_degradation"] = {
            "score": 0.0,
            "max": 25,
            "note": "No OOS data available — score penalized",
        }

    # ── 3. Cost Sensitivity Score (0-25) ──────────────────────
    if cost_sensitivity and "runs" in cost_sensitivity:
        runs = cost_sensitivity["runs"]
        sharpes = [r["metrics"]["sharpe_ratio"] for r in runs if "metrics" in r]
        returns = [r["metrics"]["total_return_pct"] for r in runs if "metrics" in r]

        if len(sharpes) >= 2:
            sharpe_std = _std(sharpes)
            return_std = _std(returns)
            sharpe_mean = abs(sum(sharpes) / len(sharpes)) if sharpes else 0.01

            # Cost sensitivity = how much variance relative to mean
            cost_var = sharpe_std / max(sharpe_mean, 0.01)

            if cost_var <= 0.05:
                cost_score = 25.0
            elif cost_var <= 0.15:
                cost_score = 20.0
            elif cost_var <= 0.3:
                cost_score = 15.0
            elif cost_var <= 0.5:
                cost_score = 10.0
            else:
                cost_score = 5.0

            components["cost_sensitivity"] = {
                "score": cost_score,
                "max": 25,
                "sharpe_variation_pct": round(cost_var * 100, 1),
                "return_std": round(return_std, 2),
                "note": f"Sharpe variation across fee levels: {cost_var*100:.1f}%",
            }
        else:
            cost_score = 12.5
            components["cost_sensitivity"] = {
                "score": 12.5, "max": 25, "note": "Insufficient cost runs",
            }
    else:
        cost_score = 0.0
        components["cost_sensitivity"] = {
            "score": 0.0, "max": 25, "note": "No cost sensitivity data — score penalized",
        }

    # ── 4. Multi-Period Stability Score (0-25) ────────────────
    per_fold = metrics.get("per_fold_results", [])
    if len(per_fold) >= 3:
        fold_win_rates = [f.get("win_rate", 0) for f in per_fold]
        fold_returns = [f.get("total_return_pct", 0) for f in per_fold]

        wr_std = _std(fold_win_rates)
        ret_std = _std(fold_returns)

        # Stability = low variance across folds
        combined_var = (wr_std + ret_std / max(abs(sum(fold_returns) / len(fold_returns)), 0.01)) / 2

        if combined_var <= 0.1:
            stability_score = 25.0
        elif combined_var <= 0.2:
            stability_score = 20.0
        elif combined_var <= 0.4:
            stability_score = 15.0
        elif combined_var <= 0.6:
            stability_score = 10.0
        else:
            stability_score = 5.0

        components["multi_period_stability"] = {
            "score": stability_score,
            "max": 25,
            "folds": len(per_fold),
            "win_rate_std": round(wr_std, 4),
            "return_std": round(ret_std, 4),
            "note": f"Across {len(per_fold)} walk-forward folds",
        }
    elif len(per_fold) >= 1:
        stability_score = 10.0
        components["multi_period_stability"] = {
            "score": 10.0, "max": 25,
            "note": f"Only {len(per_fold)} fold(s) — limited stability assessment",
        }
    else:
        stability_score = 5.0
        components["multi_period_stability"] = {
            "score": 5.0, "max": 25,
            "note": "No walk-forward data — minimal stability score",
        }

    # ── Composite Score ──────────────────────────────────────
    total = freq_score + oos_score + cost_score + stability_score
    total = max(0, min(100, total))
    total = round(total)

    grade = _score_to_grade(total)

    return {
        "score": total,
        "grade": grade,
        "components": components,
        "interpretation": _interpret_score(total, grade),
    }


def _std(values: list[float]) -> float:
    """Population standard deviation."""
    if len(values) < 2:
        return 0.0
    mean = sum(values) / len(values)
    variance = sum((v - mean) ** 2 for v in values) / len(values)
    return math.sqrt(variance)


def _score_to_grade(score: int) -> str:
    if score >= 85:
        return "A"
    elif score >= 70:
        return "B"
    elif score >= 50:
        return "C"
    elif score >= 30:
        return "D"
    return "F"


def _interpret_score(score: int, grade: str) -> str:
    interpretations = {
        "A": "High reliability — results are robust across regimes, costs, and time periods.",
        "B": "Good reliability — minor concerns in some dimensions, generally trustworthy.",
        "C": "Moderate reliability — some fragility detected. Validate with paper trading before deploying.",
        "D": "Low reliability — significant concerns. Results may not hold in live conditions.",
        "F": "Very low reliability — insufficient data or extreme sensitivity. Do not rely on these results.",
    }
    return interpretations.get(grade, "Unknown")

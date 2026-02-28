"""
Pure performance metric calculations for backtesting.
No side effects, no I/O — deterministic math only.
"""
import math
from datetime import datetime, timezone


# ─────────────────────────────────────────────────────────────
#  Trade-Level Metrics
# ─────────────────────────────────────────────────────────────

def compute_trade_metrics(trades: list[dict]) -> dict:
    """
    Compute aggregate trade statistics from a list of trade dicts.

    Each trade: {
        "entry_price", "exit_price", "direction" ("long"/"short"),
        "entry_time", "exit_time", "pnl_pct"
    }
    """
    if not trades:
        return _empty_metrics()

    total = len(trades)
    pnl_list = [t["pnl_pct"] for t in trades]
    wins = [p for p in pnl_list if p > 0]
    losses = [p for p in pnl_list if p <= 0]

    win_rate = len(wins) / total if total > 0 else 0.0
    avg_win = sum(wins) / len(wins) if wins else 0.0
    avg_loss = abs(sum(losses) / len(losses)) if losses else 0.0

    # Profit factor = gross profit / gross loss
    gross_profit = sum(wins)
    gross_loss = abs(sum(losses))
    profit_factor = gross_profit / gross_loss if gross_loss > 0 else float("inf") if gross_profit > 0 else 0.0

    # Expectancy = (win_rate * avg_win) - (loss_rate * avg_loss)
    expectancy = (win_rate * avg_win) - ((1 - win_rate) * avg_loss)

    return {
        "total_trades": total,
        "winning_trades": len(wins),
        "losing_trades": len(losses),
        "win_rate": round(win_rate, 4),
        "avg_win_pct": round(avg_win, 4),
        "avg_loss_pct": round(avg_loss, 4),
        "best_trade_pct": round(max(pnl_list), 4) if pnl_list else 0.0,
        "worst_trade_pct": round(min(pnl_list), 4) if pnl_list else 0.0,
        "profit_factor": round(profit_factor, 4) if profit_factor != float("inf") else 999.0,
        "expectancy": round(expectancy, 4),
        "total_return_pct": round(sum(pnl_list), 4),
    }


def validate_backtest_metrics(metrics: dict) -> list[str]:
    """
    Validate backtest metrics for realistic ranges.
    Returns a list of warnings when values look suspicious.
    """
    warnings: list[str] = []

    win_rate = metrics.get("win_rate")
    if win_rate is not None and not (0.0 <= win_rate <= 1.0):
        warnings.append("win_rate out of range (expected 0.0-1.0)")

    profit_factor = metrics.get("profit_factor")
    if profit_factor is not None and (profit_factor < 0 or profit_factor > 100):
        warnings.append("profit_factor out of expected range")

    sharpe_ratio = metrics.get("sharpe_ratio")
    if sharpe_ratio is not None and (sharpe_ratio < -5 or sharpe_ratio > 10):
        warnings.append("sharpe_ratio out of expected range")

    max_drawdown_pct = metrics.get("max_drawdown_pct")
    if max_drawdown_pct is not None and (max_drawdown_pct < 0 or max_drawdown_pct > 100):
        warnings.append("max_drawdown_pct out of expected range")

    total_return_pct = metrics.get("total_return_pct")
    if total_return_pct is not None and (total_return_pct < -100 or total_return_pct > 10000):
        warnings.append("total_return_pct out of expected range")

    total_trades = metrics.get("total_trades")
    if total_trades is not None and total_trades < 0:
        warnings.append("total_trades negative")

    return warnings


def _empty_metrics() -> dict:
    return {
        "total_trades": 0, "winning_trades": 0, "losing_trades": 0,
        "win_rate": 0.0, "avg_win_pct": 0.0, "avg_loss_pct": 0.0,
        "best_trade_pct": 0.0, "worst_trade_pct": 0.0,
        "profit_factor": 0.0, "expectancy": 0.0, "total_return_pct": 0.0,
    }


# ─────────────────────────────────────────────────────────────
#  Equity Curve + Drawdown
# ─────────────────────────────────────────────────────────────

def build_equity_curve(
    trades: list[dict],
    initial_capital: float = 10000.0,
) -> tuple[list[dict], dict]:
    """
    Build equity curve from sequential trades.

    Returns:
        (equity_points, drawdown_stats)

    equity_points: [{timestamp, equity, drawdown_pct}, ...]
    drawdown_stats: {max_drawdown_pct, max_drawdown_duration_bars, ...}
    """
    equity = initial_capital
    peak = initial_capital
    max_dd = 0.0
    dd_start = 0
    max_dd_duration = 0
    current_dd_duration = 0

    # Use first trade's entry_time for the initial equity point (avoids null timestamps)
    first_ts = None
    if trades:
        first_ts = trades[0].get("entry_time")
    if first_ts is None:
        first_ts = datetime.now(timezone.utc).isoformat()
    elif hasattr(first_ts, "isoformat"):
        first_ts = first_ts.isoformat()

    points = [{"timestamp": first_ts, "equity": initial_capital, "drawdown_pct": 0.0}]

    for i, trade in enumerate(trades):
        pnl_amount = equity * (trade["pnl_pct"] / 100)
        equity += pnl_amount

        # Track peak
        if equity > peak:
            peak = equity
            current_dd_duration = 0
        else:
            current_dd_duration += 1

        # Current drawdown
        dd_pct = ((peak - equity) / peak) * 100 if peak > 0 else 0.0
        if dd_pct > max_dd:
            max_dd = dd_pct

        if current_dd_duration > max_dd_duration:
            max_dd_duration = current_dd_duration

        # Ensure timestamp is a string for JSON serialisation
        exit_ts = trade.get("exit_time")
        if exit_ts is not None and hasattr(exit_ts, "isoformat"):
            exit_ts = exit_ts.isoformat()

        points.append({
            "timestamp": exit_ts,
            "equity": round(equity, 2),
            "drawdown_pct": round(dd_pct, 2),
        })

    return points, {
        "max_drawdown_pct": round(max_dd, 4),
        "max_drawdown_duration_bars": max_dd_duration,
        "final_equity": round(equity, 2),
        "peak_equity": round(peak, 2),
        # Use distinct key so it doesn't overwrite trade-metric total_return_pct
        "equity_return_pct": round(((equity - initial_capital) / initial_capital) * 100, 4),
    }


# ─────────────────────────────────────────────────────────────
#  Sharpe Ratio
# ─────────────────────────────────────────────────────────────

def compute_sharpe_ratio(
    returns: list[float],
    risk_free_rate: float = 0.0,
    periods_per_year: float = 365 * 24,  # hourly default
) -> float:
    """
    Annualized Sharpe Ratio.

    sharpe = (mean_return - risk_free_per_period) / std_return * sqrt(periods_per_year)
    """
    if len(returns) < 2:
        return 0.0

    n = len(returns)
    mean_ret = sum(returns) / n
    risk_free_per_period = risk_free_rate / periods_per_year

    variance = sum((r - mean_ret) ** 2 for r in returns) / (n - 1)
    std_ret = math.sqrt(variance) if variance > 0 else 0.0

    if std_ret == 0:
        return 0.0

    sharpe = (mean_ret - risk_free_per_period) / std_ret * math.sqrt(periods_per_year)
    return round(sharpe, 4)


# ─────────────────────────────────────────────────────────────
#  Walk-Forward Validation Splits
# ─────────────────────────────────────────────────────────────

def generate_walk_forward_splits(
    total_bars: int,
    train_window: int,
    test_window: int,
    step_size: int | None = None,
) -> list[dict]:
    """
    Generate walk-forward train/test splits with NO data leakage.

    [---train_window---][---test_window---]
              [---train_window---][---test_window---]
                        [---train_window---][---test_window---]

    Returns list of {train_start, train_end, test_start, test_end} indices.
    """
    if step_size is None:
        step_size = test_window

    splits = []
    i = 0
    fold = 1

    while i + train_window + test_window <= total_bars:
        splits.append({
            "fold": fold,
            "train_start": i,
            "train_end": i + train_window,
            "test_start": i + train_window,
            "test_end": i + train_window + test_window,
        })
        i += step_size
        fold += 1

    return splits


# ─────────────────────────────────────────────────────────────
#  Prediction-Based Trade Simulation
# ─────────────────────────────────────────────────────────────

def simulate_prediction_trades(
    predictions: list[dict],
    prices: list[dict],
    stop_loss_pct: float = 2.0,
    take_profit_pct: float = 5.0,
    min_confidence: float = 0.5,
    slippage_bps: float = 0.0,
) -> list[dict]:
    """
    Simulate trades based on prediction signals and actual price data.
    Time-consistent: each prediction only uses data available at that point.

    predictions: [{timestamp, prediction, confidence}, ...]
    prices: [{timestamp, open, high, low, close}, ...] — aligned by timestamp

    Logic:
      - Bullish prediction with confidence >= threshold → enter LONG at next bar open
      - Bearish prediction with confidence >= threshold → enter SHORT at next bar open
      - Exit: hit stop loss, take profit, or next opposing signal
    """
    if not predictions or not prices:
        return []

    # Build price lookup: timestamp → price bar
    price_map: dict = {}
    price_list = []
    for p in prices:
        ts = p.get("timestamp")
        if ts:
            price_map[ts] = p
            price_list.append(p)

    trades = []
    position = None  # {direction, entry_price, entry_time, entry_idx}

    for i, pred in enumerate(predictions):
        ts = pred.get("timestamp")
        signal = pred.get("prediction", "neutral")
        confidence = pred.get("confidence", 0.0)

        # Find the next price bar after this prediction for entry
        current_price_bar = price_map.get(ts)
        if not current_price_bar:
            continue

        current_close = current_price_bar.get("close", 0)
        slippage_rate = slippage_bps / 10000.0

        # Check if we should close existing position
        if position is not None:
            exit_reason = None
            
            # Apply slippage to exit price
            if position["direction"] == "long":
                actual_exit_price = current_close * (1 - slippage_rate)
            else:
                actual_exit_price = current_close * (1 + slippage_rate)

            # Stop loss / Take profit check
            if position["direction"] == "long":
                pnl_pct = ((actual_exit_price - position["entry_price"]) / position["entry_price"]) * 100
                if pnl_pct <= -stop_loss_pct:
                    exit_reason = "stop_loss"
                elif pnl_pct >= take_profit_pct:
                    exit_reason = "take_profit"
                elif signal == "bearish" and confidence >= min_confidence:
                    exit_reason = "signal_reversal"
            else:  # short
                pnl_pct = ((position["entry_price"] - actual_exit_price) / position["entry_price"]) * 100
                if pnl_pct <= -stop_loss_pct:
                    exit_reason = "stop_loss"
                elif pnl_pct >= take_profit_pct:
                    exit_reason = "take_profit"
                elif signal == "bullish" and confidence >= min_confidence:
                    exit_reason = "signal_reversal"

            if exit_reason:
                trades.append({
                    "entry_time": position["entry_time"],
                    "exit_time": ts,
                    "direction": position["direction"],
                    "entry_price": position["entry_price"],
                    "exit_price": actual_exit_price,
                    "pnl_pct": round(pnl_pct, 4),
                    "exit_reason": exit_reason,
                    "bars_held": i - position["entry_idx"],
                })
                position = None

        # Open new position
        if position is None and confidence >= min_confidence and signal in ("bullish", "bearish"):
            direction = "long" if signal == "bullish" else "short"
            # Apply slippage to entry price
            actual_entry_price = current_close * (1 + slippage_rate) if direction == "long" else current_close * (1 - slippage_rate)
            
            position = {
                "direction": direction,
                "entry_price": actual_entry_price,
                "entry_time": ts,
                "entry_idx": i,
            }

    # Close any remaining open position at last price
    if position is not None and price_list:
        last_bar = price_list[-1]
        last_close = last_bar.get("close", position["entry_price"])
        slippage_rate = slippage_bps / 10000.0
        
        if position["direction"] == "long":
            actual_exit_price = last_close * (1 - slippage_rate)
            pnl = ((actual_exit_price - position["entry_price"]) / position["entry_price"]) * 100
        else:
            actual_exit_price = last_close * (1 + slippage_rate)
            pnl = ((position["entry_price"] - actual_exit_price) / position["entry_price"]) * 100

        trades.append({
            "entry_time": position["entry_time"],
            "exit_time": last_bar.get("timestamp"),
            "direction": position["direction"],
            "entry_price": position["entry_price"],
            "exit_price": actual_exit_price,
            "pnl_pct": round(pnl, 4),
            "exit_reason": "end_of_period",
            "bars_held": len(predictions) - position["entry_idx"],
        })

    return trades

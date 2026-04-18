"""
Pure performance metric calculations for backtesting.
No side effects, no I/O — deterministic math only.
"""
import math
from datetime import datetime, timezone
from bisect import bisect_right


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
    if win_rate is not None:
        if not (0.0 <= win_rate <= 1.0):
            warnings.append("win_rate out of range (expected 0.0-1.0)")
        elif win_rate > 0.8:
            warnings.append("win_rate over 80% is highly suspicious (possible look-ahead leakage)")

    profit_factor = metrics.get("profit_factor")
    if profit_factor is not None and (profit_factor < 0 or profit_factor > 100):
        warnings.append("profit_factor out of expected range")

    sharpe_ratio = metrics.get("sharpe_ratio")
    if sharpe_ratio is not None:
        if sharpe_ratio < -5:
            warnings.append("sharpe_ratio excessively negative")
        elif sharpe_ratio > 3.0:
            warnings.append("sharpe_ratio > 3.0 is highly suspicious (possible overfitting/leakage)")

    sortino_ratio = metrics.get("sortino_ratio")
    if sortino_ratio is not None and (sortino_ratio < -5 or sortino_ratio > 15):
        warnings.append("sortino_ratio out of expected range")

    max_drawdown_pct = metrics.get("max_drawdown_pct")
    if max_drawdown_pct is not None and (max_drawdown_pct < 0 or max_drawdown_pct > 100):
        warnings.append("max_drawdown_pct out of expected range")

    total_return_pct = metrics.get("total_return_pct")
    if total_return_pct is not None and (total_return_pct < -100 or total_return_pct > 10000):
        warnings.append("total_return_pct out of expected range")

    annualized_return_pct = metrics.get("annualized_return_pct")
    if annualized_return_pct is not None and (annualized_return_pct < -100 or annualized_return_pct > 50000):
        warnings.append("annualized_return_pct out of expected range")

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
        "sharpe_ratio": 0.0, "sortino_ratio": 0.0, "annualized_return_pct": 0.0,
        "confidence_reliability": [],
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
        equity_before = equity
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

        # Annotate trade with USD-denominated fields (in-place, safe)
        trade["pnl_usd"] = round(pnl_amount, 2)
        trade["equity_before"] = round(equity_before, 2)
        trade["equity_after"] = round(equity, 2)
        trade["position_size_usd"] = round(equity_before, 2)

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


def compute_sortino_ratio(
    returns: list[float],
    risk_free_rate: float = 0.0,
    periods_per_year: float = 365 * 24,
) -> float:
    """
    Annualized Sortino Ratio.

    Uses downside deviation (returns below risk-free per period) instead of full std dev.
    """
    if len(returns) < 2:
        return 0.0

    n = len(returns)
    mean_ret = sum(returns) / n
    risk_free_per_period = risk_free_rate / periods_per_year

    downside = [min(0.0, r - risk_free_per_period) for r in returns]
    downside_variance = sum(d * d for d in downside) / (n - 1)
    downside_dev = math.sqrt(downside_variance) if downside_variance > 0 else 0.0

    if downside_dev == 0:
        return 0.0

    sortino = (mean_ret - risk_free_per_period) / downside_dev * math.sqrt(periods_per_year)
    return round(sortino, 4)


def compute_annualized_return(
    total_return_pct: float,
    periods: int,
    periods_per_year: float = 365 * 24,
) -> float:
    """
    Convert total return over N periods into annualized return %.

    annualized = (1 + total_return) ** (periods_per_year / periods) - 1
    """
    if periods <= 0:
        return 0.0

    growth = 1 + (total_return_pct / 100.0)
    if growth <= 0:
        return -100.0

    annualized = (growth ** (periods_per_year / periods) - 1) * 100
    return round(annualized, 4)


def compute_confidence_reliability(
    trades: list[dict],
    bucket_size: float = 0.1,
) -> list[dict]:
    """
    Build confidence reliability table from executed trades.

    Each row summarizes one confidence bucket:
      - confidence_range
      - trades
      - win_rate
      - avg_pnl_pct
      - avg_confidence
      - calibration_gap (win_rate - avg_confidence)
    """
    if not trades:
        return []

    bucket_count = int(1.0 / bucket_size)
    buckets: dict[int, dict] = {}

    for trade in trades:
        conf = trade.get("entry_confidence")
        if conf is None:
            continue

        conf = max(0.0, min(1.0, float(conf)))
        index = min(int(conf / bucket_size), bucket_count - 1)

        if index not in buckets:
            start = round(index * bucket_size, 2)
            end = round(min((index + 1) * bucket_size, 1.0), 2)
            buckets[index] = {
                "confidence_range": f"{start:.2f}-{end:.2f}",
                "range_start": start,
                "range_end": end,
                "trades": 0,
                "wins": 0,
                "sum_pnl": 0.0,
                "sum_confidence": 0.0,
            }

        bucket = buckets[index]
        bucket["trades"] += 1
        bucket["wins"] += 1 if trade.get("pnl_pct", 0.0) > 0 else 0
        bucket["sum_pnl"] += float(trade.get("pnl_pct", 0.0))
        bucket["sum_confidence"] += conf

    rows = []
    for index in sorted(buckets.keys()):
        b = buckets[index]
        count = b["trades"]
        if count == 0:
            continue

        win_rate = b["wins"] / count
        avg_confidence = b["sum_confidence"] / count
        rows.append({
            "confidence_range": b["confidence_range"],
            "trades": count,
            "win_rate": round(win_rate, 4),
            "avg_pnl_pct": round(b["sum_pnl"] / count, 4),
            "avg_confidence": round(avg_confidence, 4),
            "calibration_gap": round(win_rate - avg_confidence, 4),
        })

    return rows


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
    fee_bps: float = 10.0,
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

    def _to_utc_datetime(value) -> datetime | None:
        if value is None:
            return None
        if isinstance(value, datetime):
            dt = value
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        if isinstance(value, str):
            try:
                dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                return dt.astimezone(timezone.utc)
            except ValueError:
                return None
        return None

    def _to_epoch_seconds(value) -> int | None:
        dt = _to_utc_datetime(value)
        return int(dt.timestamp()) if dt else None

    # Prepare sorted candle index for stable alignment
    indexed_prices: list[tuple[int, dict]] = []
    for bar in prices:
        ts_epoch = _to_epoch_seconds(bar.get("timestamp"))
        if ts_epoch is None:
            continue
        indexed_prices.append((ts_epoch, bar))

    if not indexed_prices:
        return []

    indexed_prices.sort(key=lambda x: x[0])
    indexed_times = [row[0] for row in indexed_prices]

    # Sort predictions chronologically to prevent inverted entry/exit sequences
    sorted_predictions = sorted(
        [p for p in predictions if _to_epoch_seconds(p.get("timestamp")) is not None],
        key=lambda p: _to_epoch_seconds(p.get("timestamp")) or 0,
    )

    slippage_rate = slippage_bps / 10000.0
    fee_rate = fee_bps / 10000.0

    trades: list[dict] = []
    position: dict | None = None

    for pred_idx, pred in enumerate(sorted_predictions):
        pred_ts = pred.get("timestamp")
        pred_epoch = _to_epoch_seconds(pred_ts)
        if pred_epoch is None:
            continue

        signal = pred.get("prediction", "neutral")
        confidence = float(pred.get("confidence", 0.0) or 0.0)

        # Candle available at-or-before prediction timestamp
        current_idx = bisect_right(indexed_times, pred_epoch) - 1
        if current_idx < 0:
            continue

        current_bar = indexed_prices[current_idx][1]
        current_close = float(current_bar.get("close", 0.0) or 0.0)
        current_time = _to_utc_datetime(current_bar.get("timestamp"))
        if current_close <= 0 or current_time is None:
            continue

        # Exit logic (only if timeline moved at/after entry)
        if position is not None and current_idx >= position["entry_bar_idx"]:
            if position["direction"] == "long":
                actual_exit_price = current_close * (1 - slippage_rate) * (1 - fee_rate)
                pnl_pct = ((actual_exit_price - position["entry_price"]) / position["entry_price"]) * 100
                reversal = signal == "bearish" and confidence >= min_confidence
            else:
                actual_exit_price = current_close * (1 + slippage_rate) * (1 + fee_rate)
                pnl_pct = ((position["entry_price"] - actual_exit_price) / position["entry_price"]) * 100
                reversal = signal == "bullish" and confidence >= min_confidence

            exit_reason = None
            if pnl_pct <= -stop_loss_pct:
                exit_reason = "stop_loss"
            elif pnl_pct >= take_profit_pct:
                exit_reason = "take_profit"
            elif reversal:
                exit_reason = "signal_reversal"

            if exit_reason:
                entry_time = position["entry_time"]
                if current_time >= entry_time:
                    trades.append({
                        "entry_time": entry_time,
                        "exit_time": current_time,
                        "direction": position["direction"],
                        "entry_price": position["entry_price"],
                        "exit_price": actual_exit_price,
                        "pnl_pct": round(pnl_pct, 4),
                        "exit_reason": exit_reason,
                        "bars_held": max(1, current_idx - position["entry_bar_idx"] + 1),
                        "entry_confidence": position.get("entry_confidence"),
                    })
                position = None

        # Entry logic: execute on NEXT bar open (avoids look-ahead bias)
        if position is None and confidence >= min_confidence and signal in ("bullish", "bearish"):
            entry_bar_idx = current_idx + 1
            if entry_bar_idx >= len(indexed_prices):
                continue

            entry_bar = indexed_prices[entry_bar_idx][1]
            entry_open = float(entry_bar.get("open", entry_bar.get("close", 0.0)) or 0.0)
            entry_time = _to_utc_datetime(entry_bar.get("timestamp"))
            if entry_open <= 0 or entry_time is None:
                continue

            direction = "long" if signal == "bullish" else "short"
            if direction == "long":
                actual_entry_price = entry_open * (1 + slippage_rate) * (1 + fee_rate)
            else:
                actual_entry_price = entry_open * (1 - slippage_rate) * (1 - fee_rate)

            position = {
                "direction": direction,
                "entry_price": actual_entry_price,
                "entry_time": entry_time,
                "entry_pred_idx": pred_idx,
                "entry_bar_idx": entry_bar_idx,
                "entry_confidence": confidence,
            }

    # Close remaining position at last available close
    if position is not None:
        last_epoch, last_bar = indexed_prices[-1]
        last_close = float(last_bar.get("close", position["entry_price"]) or position["entry_price"])
        last_time = _to_utc_datetime(last_bar.get("timestamp"))

        if last_close > 0 and last_time is not None and last_time >= position["entry_time"]:
            if position["direction"] == "long":
                actual_exit_price = last_close * (1 - slippage_rate) * (1 - fee_rate)
                pnl = ((actual_exit_price - position["entry_price"]) / position["entry_price"]) * 100
            else:
                actual_exit_price = last_close * (1 + slippage_rate) * (1 + fee_rate)
                pnl = ((position["entry_price"] - actual_exit_price) / position["entry_price"]) * 100

            trades.append({
                "entry_time": position["entry_time"],
                "exit_time": last_time,
                "direction": position["direction"],
                "entry_price": position["entry_price"],
                "exit_price": actual_exit_price,
                "pnl_pct": round(pnl, 4),
                "exit_reason": "end_of_period",
                "bars_held": max(1, len(indexed_prices) - position["entry_bar_idx"]),
                "entry_confidence": position.get("entry_confidence"),
            })

    # Ensure deterministic chronological output for UI
    trades.sort(key=lambda t: (_to_epoch_seconds(t.get("entry_time")) or 0, _to_epoch_seconds(t.get("exit_time")) or 0))
    return trades

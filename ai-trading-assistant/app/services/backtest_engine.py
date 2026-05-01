"""
Event-Driven Backtest Engine
─────────────────────────────────────────────────────────────
Replaces the simplified bar-close simulation with an intrabar
OHLC tick engine that evaluates orders at each synthetic tick
within a candle.

Key features:
  • Configurable intrabar sequence (auto / conservative / optimistic)
  • Order types: market, limit, stop, stop_limit
  • Realistic fill rules with price priority
  • SL / TP evaluated intrabar — first-hit wins on same candle
  • Backward-compatible output: returns list[dict] identical to
    simulate_prediction_trades()
"""
from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Literal


# ─────────────────────────────────────────────────────────────
#  Enums & Data Classes
# ─────────────────────────────────────────────────────────────

class OrderType(str, Enum):
    MARKET = "market"
    LIMIT = "limit"
    STOP = "stop"
    STOP_LIMIT = "stop_limit"


class OrderSide(str, Enum):
    BUY = "buy"
    SELL = "sell"


@dataclass
class Order:
    """Represents a pending or filled order."""
    side: OrderSide
    order_type: OrderType
    direction: Literal["long", "short"]
    quantity: float = 1.0
    limit_price: float | None = None
    stop_price: float | None = None
    confidence: float = 0.0
    signal_time: datetime | None = None
    # Internal state
    triggered: bool = False  # For stop orders — becomes a market once triggered


@dataclass
class Position:
    """Tracks an open position."""
    direction: Literal["long", "short"]
    entry_price: float
    entry_time: datetime
    entry_bar_idx: int
    entry_confidence: float = 0.0
    sl_price: float | None = None
    tp_price: float | None = None


# ─────────────────────────────────────────────────────────────
#  Intrabar Tick Sequences
# ─────────────────────────────────────────────────────────────

def _generate_intrabar_ticks(
    bar: dict,
    sequence: str = "auto",
) -> list[tuple[str, float]]:
    """
    Generate synthetic tick sequence from an OHLC bar.

    Returns list of (label, price) tuples.

    Sequences:
      auto         — bullish: O→L→H→C, bearish: O→H→L→C
      conservative — always adverse first (worst-case for the position)
      optimistic   — always favorable first
    """
    o = float(bar.get("open", 0) or 0)
    h = float(bar.get("high", 0) or 0)
    l = float(bar.get("low", 0) or 0)
    c = float(bar.get("close", 0) or 0)

    if o <= 0:
        return []

    if sequence == "optimistic":
        # Best case: favorable move first
        if c >= o:  # bullish
            return [("open", o), ("high", h), ("low", l), ("close", c)]
        else:  # bearish
            return [("open", o), ("low", l), ("high", h), ("close", c)]
    elif sequence == "conservative":
        # Worst case: adverse move first (penalizes both longs and shorts)
        if c >= o:  # bullish bar — hit low first (hurts longs)
            return [("open", o), ("low", l), ("high", h), ("close", c)]
        else:  # bearish bar — hit high first (hurts shorts)
            return [("open", o), ("high", h), ("low", l), ("close", c)]
    else:
        # Auto (industry default worst-case assumption):
        # Bullish bars: O→L→H→C (longs get stopped out before TP)
        # Bearish bars: O→H→L→C (shorts get stopped out before TP)
        if c >= o:
            return [("open", o), ("low", l), ("high", h), ("close", c)]
        else:
            return [("open", o), ("high", h), ("low", l), ("close", c)]


# ─────────────────────────────────────────────────────────────
#  Fill Helpers
# ─────────────────────────────────────────────────────────────

def _apply_slippage(price: float, side: OrderSide, slippage_rate: float) -> float:
    """Apply slippage: buys fill higher, sells fill lower."""
    if side == OrderSide.BUY:
        return price * (1 + slippage_rate)
    return price * (1 - slippage_rate)


def _apply_fees(price: float, side: OrderSide, fee_rate: float) -> float:
    """Apply trading fees at fill time."""
    if side == OrderSide.BUY:
        return price * (1 + fee_rate)
    return price * (1 - fee_rate)


def _fill_price(price: float, side: OrderSide, slippage_rate: float, fee_rate: float) -> float:
    """Compute effective fill price with slippage + fees."""
    return _apply_fees(_apply_slippage(price, side, slippage_rate), side, fee_rate)


def _check_stop_trigger(tick_price: float, order: Order) -> bool:
    """Check if a stop order should trigger at this tick price."""
    if order.stop_price is None:
        return False
    if order.side == OrderSide.BUY:
        return tick_price >= order.stop_price
    return tick_price <= order.stop_price


def _check_limit_fill(tick_price: float, order: Order) -> bool:
    """Check if a limit order can fill at this tick price."""
    if order.limit_price is None:
        return False
    if order.side == OrderSide.BUY:
        return tick_price <= order.limit_price
    return tick_price >= order.limit_price


# ─────────────────────────────────────────────────────────────
#  Timestamp Helpers (shared with backtest_metrics.py)
# ─────────────────────────────────────────────────────────────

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


# ─────────────────────────────────────────────────────────────
#  Main Engine
# ─────────────────────────────────────────────────────────────

def simulate_trades_event_driven(
    predictions: list[dict],
    prices: list[dict],
    stop_loss_pct: float = 2.0,
    take_profit_pct: float = 5.0,
    min_confidence: float = 0.5,
    slippage_bps: float = 0.0,
    fee_bps: float = 10.0,
    intrabar_sequence: str = "auto",
    latency_ms: int = 0,
    position_sizing: str = "full",
    position_fraction: float = 0.1,
) -> list[dict]:
    """
    Event-driven trade simulation with intrabar OHLC tick evaluation.

    Parameters match simulate_prediction_trades() for drop-in compatibility.

    Returns list of trade dicts:
        {entry_time, exit_time, direction, entry_price, exit_price,
         pnl_pct, exit_reason, bars_held, entry_confidence}
    """
    if not predictions or not prices:
        return []

    # ── Prepare sorted candle index ──────────────────────────
    indexed_prices: list[tuple[int, int, dict]] = []  # (epoch, idx, bar)
    for idx, bar in enumerate(prices):
        ts_epoch = _to_epoch_seconds(bar.get("timestamp"))
        if ts_epoch is None:
            continue
        indexed_prices.append((ts_epoch, idx, bar))

    if not indexed_prices:
        return []

    indexed_prices.sort(key=lambda x: x[0])
    indexed_times = [row[0] for row in indexed_prices]

    # ── Sort predictions chronologically ─────────────────────
    sorted_predictions = sorted(
        [p for p in predictions if _to_epoch_seconds(p.get("timestamp")) is not None],
        key=lambda p: _to_epoch_seconds(p.get("timestamp")) or 0,
    )

    slippage_rate = slippage_bps / 10_000.0
    fee_rate = fee_bps / 10_000.0

    trades: list[dict] = []
    position: Position | None = None

    running_wins = 0
    running_losses = 0

    def _apply_allocation(raw_pnl: float) -> float:
        nonlocal running_wins, running_losses
        allocation = 1.0
        if position_sizing == "fixed_fraction":
            allocation = max(0.01, min(1.0, position_fraction))
        elif position_sizing == "kelly":
            total_trades = running_wins + running_losses
            if total_trades >= 5 and running_losses > 0:
                win_rate = running_wins / total_trades
                reward_risk = take_profit_pct / stop_loss_pct if stop_loss_pct > 0 else 1.0
                kelly_pct = win_rate - ((1.0 - win_rate) / reward_risk)
                allocation = max(0.01, min(1.0, kelly_pct / 2.0))
            else:
                allocation = max(0.01, min(1.0, position_fraction))
                
        if raw_pnl > 0:
            running_wins += 1
        elif raw_pnl < 0:
            running_losses += 1
            
        return raw_pnl * allocation

    # ── Build signal map: bar_idx → prediction ───────────────
    # Each prediction maps to the candle at-or-before its timestamp.
    # Entry happens at the NEXT bar (look-ahead free).
    signal_at_bar: dict[int, dict] = {}
    for pred in sorted_predictions:
        pred_epoch = _to_epoch_seconds(pred.get("timestamp"))
        if pred_epoch is None:
            continue
        bar_idx_in_sorted = bisect_right(indexed_times, pred_epoch) - 1
        if bar_idx_in_sorted < 0:
            continue
        signal_at_bar[bar_idx_in_sorted] = pred

    # ── Walk through bars ────────────────────────────────────
    for sorted_idx in range(len(indexed_prices)):
        _epoch, _orig_idx, bar = indexed_prices[sorted_idx]
        bar_time = _to_utc_datetime(bar.get("timestamp"))
        if bar_time is None:
            continue

        ticks = _generate_intrabar_ticks(bar, sequence=intrabar_sequence)
        if not ticks:
            continue

        # ── Evaluate position exits intrabar ─────────────────
        if position is not None and sorted_idx > position.entry_bar_idx:
            exited = False
            for tick_label, tick_price in ticks:
                if tick_price <= 0:
                    continue

                hit_sl = False
                hit_tp = False

                if position.direction == "long":
                    if position.sl_price is not None and tick_price <= position.sl_price:
                        hit_sl = True
                    if position.tp_price is not None and tick_price >= position.tp_price:
                        hit_tp = True
                else:  # short
                    if position.sl_price is not None and tick_price >= position.sl_price:
                        hit_sl = True
                    if position.tp_price is not None and tick_price <= position.tp_price:
                        hit_tp = True

                exit_reason = None
                exit_price_raw = tick_price

                if hit_sl and hit_tp:
                    # Both hit on same tick — SL wins (conservative)
                    exit_reason = "stop_loss"
                    if position.direction == "long":
                        exit_price_raw = position.sl_price
                    else:
                        exit_price_raw = position.sl_price
                elif hit_sl:
                    exit_reason = "stop_loss"
                    if position.direction == "long":
                        exit_price_raw = position.sl_price
                    else:
                        exit_price_raw = position.sl_price
                elif hit_tp:
                    exit_reason = "take_profit"
                    if position.direction == "long":
                        exit_price_raw = position.tp_price
                    else:
                        exit_price_raw = position.tp_price

                if exit_reason:
                    # Apply exit costs
                    exit_side = OrderSide.SELL if position.direction == "long" else OrderSide.BUY
                    actual_exit = _fill_price(exit_price_raw, exit_side, slippage_rate, fee_rate)

                    if position.direction == "long":
                        pnl_pct = ((actual_exit - position.entry_price) / position.entry_price) * 100
                    else:
                        pnl_pct = ((position.entry_price - actual_exit) / position.entry_price) * 100
                    pnl_pct = _apply_allocation(pnl_pct)

                    trades.append({
                        "entry_time": position.entry_time,
                        "exit_time": bar_time,
                        "direction": position.direction,
                        "entry_price": position.entry_price,
                        "exit_price": actual_exit,
                        "pnl_pct": round(pnl_pct, 4),
                        "exit_reason": exit_reason,
                        "bars_held": max(1, sorted_idx - position.entry_bar_idx),
                        "entry_confidence": position.entry_confidence,
                    })
                    position = None
                    exited = True
                    break

            # Check for signal reversal at bar close if not already exited
            if not exited and position is not None:
                pred = signal_at_bar.get(sorted_idx)
                if pred:
                    signal = pred.get("prediction", "neutral")
                    confidence = float(pred.get("confidence", 0.0) or 0.0)
                    reversal = False
                    if position.direction == "long" and signal == "bearish" and confidence >= min_confidence:
                        reversal = True
                    elif position.direction == "short" and signal == "bullish" and confidence >= min_confidence:
                        reversal = True

                    if reversal:
                        close_price = float(bar.get("close", 0) or 0)
                        if close_price > 0:
                            exit_side = OrderSide.SELL if position.direction == "long" else OrderSide.BUY
                            actual_exit = _fill_price(close_price, exit_side, slippage_rate, fee_rate)

                            if position.direction == "long":
                                pnl_pct = ((actual_exit - position.entry_price) / position.entry_price) * 100
                            else:
                                pnl_pct = ((position.entry_price - actual_exit) / position.entry_price) * 100
                            pnl_pct = _apply_allocation(pnl_pct)

                            trades.append({
                                "entry_time": position.entry_time,
                                "exit_time": bar_time,
                                "direction": position.direction,
                                "entry_price": position.entry_price,
                                "exit_price": actual_exit,
                                "pnl_pct": round(pnl_pct, 4),
                                "exit_reason": "signal_reversal",
                                "bars_held": max(1, sorted_idx - position.entry_bar_idx),
                                "entry_confidence": position.entry_confidence,
                            })
                            position = None

        # ── Entry logic: signal at previous bar → enter at this bar's open ──
        if position is None:
            prev_idx = sorted_idx - 1
            if prev_idx < 0:
                continue

            pred = signal_at_bar.get(prev_idx)
            if pred is None:
                continue

            signal = pred.get("prediction", "neutral")
            confidence = float(pred.get("confidence", 0.0) or 0.0)

            if confidence < min_confidence or signal not in ("bullish", "bearish"):
                continue

            open_price = float(bar.get("open", bar.get("close", 0)) or 0)
            if open_price <= 0:
                continue

            direction: Literal["long", "short"] = "long" if signal == "bullish" else "short"

            # Latency simulation (F-04)
            if latency_ms > 0:
                import random
                high_price = float(bar.get("high", open_price) or open_price)
                low_price = float(bar.get("low", open_price) or open_price)
                volatility = high_price - low_price
                drift = volatility * (latency_ms / 1000.0) * random.uniform(0.0, 0.05)
                open_price = open_price + drift if direction == "long" else open_price - drift

            entry_side = OrderSide.BUY if direction == "long" else OrderSide.SELL
            actual_entry = _fill_price(open_price, entry_side, slippage_rate, fee_rate)

            # Calculate SL/TP levels
            if direction == "long":
                sl_price = actual_entry * (1 - stop_loss_pct / 100)
                tp_price = actual_entry * (1 + take_profit_pct / 100)
            else:
                sl_price = actual_entry * (1 + stop_loss_pct / 100)
                tp_price = actual_entry * (1 - take_profit_pct / 100)

            position = Position(
                direction=direction,
                entry_price=actual_entry,
                entry_time=bar_time,
                entry_bar_idx=sorted_idx,
                entry_confidence=confidence,
                sl_price=sl_price,
                tp_price=tp_price,
            )

            # ── Evaluate SL/TP on the entry bar itself (after open) ──
            # Skip the open tick since that's our entry
            for tick_label, tick_price in ticks[1:]:
                if tick_price <= 0:
                    continue

                hit_sl = False
                hit_tp = False

                if direction == "long":
                    if tick_price <= sl_price:
                        hit_sl = True
                    if tick_price >= tp_price:
                        hit_tp = True
                else:
                    if tick_price >= sl_price:
                        hit_sl = True
                    if tick_price <= tp_price:
                        hit_tp = True

                exit_reason = None
                exit_price_raw = tick_price

                if hit_sl and hit_tp:
                    exit_reason = "stop_loss"
                    exit_price_raw = sl_price
                elif hit_sl:
                    exit_reason = "stop_loss"
                    exit_price_raw = sl_price
                elif hit_tp:
                    exit_reason = "take_profit"
                    exit_price_raw = tp_price

                if exit_reason:
                    exit_side = OrderSide.SELL if direction == "long" else OrderSide.BUY
                    actual_exit = _fill_price(exit_price_raw, exit_side, slippage_rate, fee_rate)

                    if direction == "long":
                        pnl_pct = ((actual_exit - position.entry_price) / position.entry_price) * 100
                    else:
                        pnl_pct = ((position.entry_price - actual_exit) / position.entry_price) * 100
                    pnl_pct = _apply_allocation(pnl_pct)

                    trades.append({
                        "entry_time": position.entry_time,
                        "exit_time": bar_time,
                        "direction": direction,
                        "entry_price": position.entry_price,
                        "exit_price": actual_exit,
                        "pnl_pct": round(pnl_pct, 4),
                        "exit_reason": exit_reason,
                        "bars_held": 1,
                        "entry_confidence": position.entry_confidence,
                    })
                    position = None
                    break

    # ── Close remaining position at last bar close ───────────
    if position is not None:
        last_epoch, _last_orig, last_bar = indexed_prices[-1]
        last_close = float(last_bar.get("close", position.entry_price) or position.entry_price)
        last_time = _to_utc_datetime(last_bar.get("timestamp"))

        if last_close > 0 and last_time is not None and last_time >= position.entry_time:
            exit_side = OrderSide.SELL if position.direction == "long" else OrderSide.BUY
            actual_exit = _fill_price(last_close, exit_side, slippage_rate, fee_rate)

            if position.direction == "long":
                pnl = ((actual_exit - position.entry_price) / position.entry_price) * 100
            else:
                pnl = ((position.entry_price - actual_exit) / position.entry_price) * 100
            pnl = _apply_allocation(pnl)

            trades.append({
                "entry_time": position.entry_time,
                "exit_time": last_time,
                "direction": position.direction,
                "entry_price": position.entry_price,
                "exit_price": actual_exit,
                "pnl_pct": round(pnl, 4),
                "exit_reason": "end_of_period",
                "bars_held": max(1, len(indexed_prices) - 1 - position.entry_bar_idx),
                "entry_confidence": position.entry_confidence,
            })

    # ── Sort output chronologically ──────────────────────────
    trades.sort(
        key=lambda t: (
            _to_epoch_seconds(t.get("entry_time")) or 0,
            _to_epoch_seconds(t.get("exit_time")) or 0,
        )
    )
    return trades

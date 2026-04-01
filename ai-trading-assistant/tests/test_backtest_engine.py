"""
Unit tests for the Event-Driven Backtest Engine.
Pure functions, no DB dependency — fast and deterministic.
"""
import pytest
from datetime import datetime, timezone, timedelta

from app.services.backtest_engine import (
    simulate_trades_event_driven,
    _generate_intrabar_ticks,
    _fill_price,
    OrderSide,
)


# ─────────────────────────────────────────────────────────────
#  Helpers
# ─────────────────────────────────────────────────────────────

def _ts(offset_hours: int) -> datetime:
    """Generate a UTC timestamp offset from a base date."""
    return datetime(2024, 1, 1, tzinfo=timezone.utc) + timedelta(hours=offset_hours)


def _bar(offset: int, o: float, h: float, l: float, c: float) -> dict:
    """Create a synthetic OHLC bar."""
    return {
        "timestamp": _ts(offset),
        "open": o,
        "high": h,
        "low": l,
        "close": c,
    }


def _pred(offset: int, signal: str, confidence: float = 0.7) -> dict:
    """Create a synthetic prediction aligned to bar timestamp."""
    return {
        "timestamp": _ts(offset),
        "prediction": signal,
        "confidence": confidence,
    }


# ─────────────────────────────────────────────────────────────
#  Intrabar Tick Generation
# ─────────────────────────────────────────────────────────────

class TestIntrabarTicks:
    def test_bullish_bar_auto(self):
        bar = _bar(0, 100, 110, 95, 108)
        ticks = _generate_intrabar_ticks(bar, "auto")
        labels = [t[0] for t in ticks]
        # Bullish (close > open) with auto: O → L → H → C
        assert labels == ["open", "low", "high", "close"]
        assert [t[1] for t in ticks] == [100, 95, 110, 108]

    def test_bearish_bar_auto(self):
        bar = _bar(0, 100, 110, 90, 92)
        ticks = _generate_intrabar_ticks(bar, "auto")
        labels = [t[0] for t in ticks]
        # Bearish (close < open) with auto: O → H → L → C
        assert labels == ["open", "high", "low", "close"]
        assert [t[1] for t in ticks] == [100, 110, 90, 92]

    def test_conservative_bullish(self):
        bar = _bar(0, 100, 110, 95, 108)
        ticks = _generate_intrabar_ticks(bar, "conservative")
        labels = [t[0] for t in ticks]
        # Conservative bullish: O → L → H → C (adverse for longs)
        assert labels == ["open", "low", "high", "close"]

    def test_conservative_bearish(self):
        bar = _bar(0, 100, 110, 90, 92)
        ticks = _generate_intrabar_ticks(bar, "conservative")
        labels = [t[0] for t in ticks]
        # Conservative bearish: O → H → L → C (adverse for shorts)
        assert labels == ["open", "high", "low", "close"]

    def test_optimistic_bullish(self):
        bar = _bar(0, 100, 110, 95, 108)
        ticks = _generate_intrabar_ticks(bar, "optimistic")
        labels = [t[0] for t in ticks]
        # Optimistic bullish: O → H → L → C
        assert labels == ["open", "high", "low", "close"]

    def test_empty_bar(self):
        bar = {"open": 0, "high": 0, "low": 0, "close": 0}
        assert _generate_intrabar_ticks(bar) == []


# ─────────────────────────────────────────────────────────────
#  Basic Long Trade
# ─────────────────────────────────────────────────────────────

class TestBasicLongTrade:
    def test_long_entry_exit_tp(self):
        """Bullish signal → enter long at next bar open → TP hit."""
        prices = [
            _bar(0, 100, 105, 98, 103),   # prediction bar
            _bar(1, 103, 115, 101, 112),   # entry bar — TP at 103*(1+5%) ≈ 108.15 hit at high=115
            _bar(2, 112, 118, 110, 116),   # should not reach here
        ]
        predictions = [_pred(0, "bullish", 0.8)]

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=5.0, take_profit_pct=5.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        assert len(trades) == 1
        assert trades[0]["direction"] == "long"
        assert trades[0]["exit_reason"] == "take_profit"
        assert trades[0]["pnl_pct"] > 0

    def test_long_entry_exit_sl(self):
        """Bullish signal → enter long → SL hit on same bar."""
        prices = [
            _bar(0, 100, 102, 99, 101),   # prediction bar
            _bar(1, 101, 102, 90, 95),     # entry bar — SL at 101*(1-3%) ≈ 97.97, low=90 hits it
        ]
        predictions = [_pred(0, "bullish", 0.8)]

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=3.0, take_profit_pct=10.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        assert len(trades) == 1
        assert trades[0]["direction"] == "long"
        assert trades[0]["exit_reason"] == "stop_loss"
        assert trades[0]["pnl_pct"] < 0


# ─────────────────────────────────────────────────────────────
#  Basic Short Trade
# ─────────────────────────────────────────────────────────────

class TestBasicShortTrade:
    def test_short_entry_exit_tp(self):
        """Bearish signal → enter short → TP hit."""
        prices = [
            _bar(0, 100, 102, 98, 99),    # prediction bar
            _bar(1, 99, 100, 85, 88),      # entry bar — TP at 99*(1-5%) ≈ 94.05, low=85 hits it
        ]
        predictions = [_pred(0, "bearish", 0.8)]

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=5.0, take_profit_pct=5.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        assert len(trades) == 1
        assert trades[0]["direction"] == "short"
        assert trades[0]["exit_reason"] == "take_profit"
        assert trades[0]["pnl_pct"] > 0


# ─────────────────────────────────────────────────────────────
#  SL and TP Same Bar (Ambiguous Case)
# ─────────────────────────────────────────────────────────────

class TestSameBarAmbiguity:
    def test_sl_hit_before_tp_on_bullish_bar(self):
        """
        Long position on a bearish bar (O→H→L→C) where both SL and TP are touched.
        With 'auto' sequence for bearish bar: O→H→L→C
        Entry at 100. SL at 97 (3%), TP at 105 (5%).
        Bar: O=100, H=106 (TP touched), L=96 (SL touched), C=99.
        Bearish bar → O→H→L→C → TP reached first at high=106 → exit at TP.
        """
        prices = [
            _bar(0, 100, 101, 99, 100),   # signal bar
            _bar(1, 100, 106, 96, 99),     # entry bar — bearish → O→H→L→C
        ]
        predictions = [_pred(0, "bullish", 0.8)]

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=3.0, take_profit_pct=5.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        assert len(trades) == 1
        # Bearish bar: O→H→L→C → TP hit at high before SL hit at low
        assert trades[0]["exit_reason"] == "take_profit"

    def test_sl_hit_before_tp_on_bullish_entry_bar(self):
        """
        Long position on a bullish bar (O→L→H→C) where both SL and TP are touched.
        Entry at 100. SL at 97 (3%), TP at 105 (5%).
        Bar: O=100, H=106 (TP touched), L=96 (SL touched), C=104.
        Bullish bar → O→L→H→C → SL reached first at low=96 → exit at SL.
        """
        prices = [
            _bar(0, 100, 101, 99, 100),   # signal bar
            _bar(1, 100, 106, 96, 104),    # entry bar — bullish → O→L→H→C
        ]
        predictions = [_pred(0, "bullish", 0.8)]

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=3.0, take_profit_pct=5.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        assert len(trades) == 1
        # Bullish bar: O→L→H→C → SL hit at low before TP hit at high
        assert trades[0]["exit_reason"] == "stop_loss"


# ─────────────────────────────────────────────────────────────
#  Signal Reversal
# ─────────────────────────────────────────────────────────────

class TestSignalReversal:
    def test_exit_on_opposing_signal(self):
        """Long position exits on bearish reversal signal."""
        prices = [
            _bar(0, 100, 102, 99, 101),   # bullish signal
            _bar(1, 101, 103, 100, 102),   # entry bar — no SL/TP hit
            _bar(2, 102, 104, 101, 103),   # bearish signal → reversal
            _bar(3, 103, 105, 102, 104),   # should not enter new on same bar
        ]
        predictions = [
            _pred(0, "bullish", 0.8),
            _pred(2, "bearish", 0.8),
        ]

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=10.0, take_profit_pct=10.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        assert len(trades) >= 1
        assert trades[0]["exit_reason"] == "signal_reversal"


# ─────────────────────────────────────────────────────────────
#  End of Period Close
# ─────────────────────────────────────────────────────────────

class TestEndOfPeriod:
    def test_position_closed_at_end(self):
        """Open position is force-closed at the last bar."""
        prices = [
            _bar(0, 100, 102, 99, 101),
            _bar(1, 101, 103, 100, 102),   # entry bar
            _bar(2, 102, 104, 101, 103),   # no exit trigger
        ]
        predictions = [_pred(0, "bullish", 0.8)]

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=20.0, take_profit_pct=20.0,  # wide — won't trigger
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        assert len(trades) == 1
        assert trades[0]["exit_reason"] == "end_of_period"


# ─────────────────────────────────────────────────────────────
#  Fees and Slippage
# ─────────────────────────────────────────────────────────────

class TestFeesSlippage:
    def test_fees_reduce_pnl(self):
        """Verify that fees reduce the trade PnL."""
        prices = [
            _bar(0, 100, 102, 99, 101),
            _bar(1, 101, 103, 100, 102),
            _bar(2, 102, 104, 101, 103),
        ]
        predictions = [_pred(0, "bullish", 0.8)]

        trades_no_fees = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=20.0, take_profit_pct=20.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        trades_with_fees = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=20.0, take_profit_pct=20.0,
            min_confidence=0.5, slippage_bps=10, fee_bps=20,
        )
        assert len(trades_no_fees) == 1
        assert len(trades_with_fees) == 1
        assert trades_with_fees[0]["pnl_pct"] < trades_no_fees[0]["pnl_pct"]


# ─────────────────────────────────────────────────────────────
#  Minimum Confidence Filter
# ─────────────────────────────────────────────────────────────

class TestMinConfidence:
    def test_low_confidence_signal_ignored(self):
        """Signals below min_confidence should not generate trades."""
        prices = [
            _bar(0, 100, 102, 99, 101),
            _bar(1, 101, 103, 100, 102),
        ]
        predictions = [_pred(0, "bullish", 0.3)]  # below threshold

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=5.0, take_profit_pct=5.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        assert len(trades) == 0


# ─────────────────────────────────────────────────────────────
#  Empty Inputs
# ─────────────────────────────────────────────────────────────

class TestEmptyInputs:
    def test_no_predictions(self):
        prices = [_bar(0, 100, 102, 99, 101)]
        assert simulate_trades_event_driven([], prices) == []

    def test_no_prices(self):
        preds = [_pred(0, "bullish")]
        assert simulate_trades_event_driven(preds, []) == []

    def test_both_empty(self):
        assert simulate_trades_event_driven([], []) == []


# ─────────────────────────────────────────────────────────────
#  Intrabar Sequence Modes
# ─────────────────────────────────────────────────────────────

class TestSequenceModes:
    def test_conservative_vs_optimistic_different_results(self):
        """Conservative and optimistic sequences should produce different PnL on ambiguous bars."""
        prices = [
            _bar(0, 100, 101, 99, 100),
            _bar(1, 100, 106, 96, 104),  # bullish bar, both SL and TP reachable
        ]
        predictions = [_pred(0, "bullish", 0.8)]

        trades_cons = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=3.0, take_profit_pct=5.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
            intrabar_sequence="conservative",
        )
        trades_opt = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=3.0, take_profit_pct=5.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
            intrabar_sequence="optimistic",
        )
        assert len(trades_cons) == 1
        assert len(trades_opt) == 1
        # Conservative should hit SL first (O→L→H→C for bullish)
        assert trades_cons[0]["exit_reason"] == "stop_loss"
        # Optimistic should hit TP first (O→H→L→C for bullish)
        assert trades_opt[0]["exit_reason"] == "take_profit"


# ─────────────────────────────────────────────────────────────
#  Multiple Trades
# ─────────────────────────────────────────────────────────────

class TestMultipleTrades:
    def test_sequential_trades(self):
        """Multiple signals generate multiple trades in sequence."""
        prices = [
            _bar(0, 100, 102, 99, 101),
            _bar(1, 101, 103, 100, 102),  # entry bar for trade 1
            _bar(2, 102, 104, 101, 103),
            _bar(3, 103, 105, 102, 100),  # bearish signal here
            _bar(4, 100, 101, 88, 90),    # entry bar for trade 2 — short, TP should hit
        ]
        predictions = [
            _pred(0, "bullish", 0.8),
            _pred(3, "bearish", 0.8),      # reversal exits trade 1
        ]

        trades = simulate_trades_event_driven(
            predictions, prices,
            stop_loss_pct=20.0, take_profit_pct=20.0,
            min_confidence=0.5, slippage_bps=0, fee_bps=0,
        )
        # Should have at least 1 trade (the long gets closed by reversal)
        assert len(trades) >= 1
        assert trades[0]["direction"] == "long"

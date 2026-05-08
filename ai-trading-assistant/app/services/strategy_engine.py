"""
Strategy Engine Service
CRUD operations + signal evaluation for user-defined trading strategies.
"""
import logging
import uuid
from datetime import datetime, timezone

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.strategies_repo import StrategiesRepository, StrategySignalsRepository
from app.repositories.market_data_repo import MarketDataRepository
from app.services.indicators import compute_rsi, compute_macd, compute_bollinger, compute_volume_features, compute_atr

logger = logging.getLogger(__name__)


class StrategyService:
    """Manage strategies and evaluate signals."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.strategies_repo = StrategiesRepository(db)
        self.signals_repo = StrategySignalsRepository(db)
        self.market_repo = MarketDataRepository(db)

    # ── CRUD ──────────────────────────────────────────────────

    async def create_strategy(self, user_id: str, data: dict) -> dict:
        """Create a new strategy."""
        strategy_id = f"str_{uuid.uuid4().hex[:8]}"
        now = datetime.now(timezone.utc)
        doc = {
            "strategy_id": strategy_id,
            "user_id": user_id,
            "name": data["name"],
            "symbol": data.get("symbol", "HBAR/USDT"),
            "description": data.get("description", ""),
            "entry_rules": data.get("entry_rules", {}),
            "exit_rules": data.get("exit_rules", {"take_profit_pct": 5.0, "stop_loss_pct": 2.0}),
            "position_sizing": data.get("position_sizing", {"method": "percent", "risk_percent": 2.0}),
            "max_trades_per_day": data.get("max_trades_per_day", 5),
            "status": "draft",
            "version": 1,
            "stats": {
                "total_signals": 0,
                "confirmed_signals": 0,
                "skipped_signals": 0,
                "win_count": 0,
                "loss_count": 0,
                "total_pnl": 0.0,
            },
            "created_at": now,
            "updated_at": now,
        }
        await self.strategies_repo.create_strategy(doc)
        logger.info("Created strategy %s: %s", strategy_id, data["name"])
        doc.pop("_id", None)
        return doc

    async def get_strategy(self, strategy_id: str, user_id: str) -> dict | None:
        return await self.strategies_repo.get_by_id(strategy_id, user_id=user_id)

    async def list_strategies(self, user_id: str = "default", **kwargs) -> list[dict]:
        return await self.strategies_repo.list_strategies(user_id=user_id, **kwargs)

    async def update_strategy(self, strategy_id: str, user_id: str, updates: dict) -> dict | None:
        """Update a strategy. Cannot update an active strategy."""
        existing = await self.strategies_repo.get_by_id(strategy_id, user_id=user_id)
        if not existing:
            return None
        if existing.get("status") == "active" and "status" not in updates:
            raise ValueError("Cannot modify an active strategy. Disable it first.")

        updates["updated_at"] = datetime.now(timezone.utc)
        updates["version"] = existing.get("version", 1) + 1
        await self.strategies_repo.update_strategy(strategy_id, updates, user_id=user_id)
        return await self.strategies_repo.get_by_id(strategy_id, user_id=user_id)

    async def enable_strategy(self, strategy_id: str, user_id: str) -> dict | None:
        return await self.update_strategy(strategy_id, user_id, {"status": "active"})

    async def disable_strategy(self, strategy_id: str, user_id: str) -> dict | None:
        return await self.update_strategy(strategy_id, user_id, {"status": "disabled"})

    async def delete_strategy(self, strategy_id: str, user_id: str) -> bool:
        count = await self.strategies_repo.delete_strategy(strategy_id, user_id=user_id)
        return count > 0

    async def clone_strategy(self, strategy_id: str, user_id: str) -> dict | None:
        """Clone an existing strategy with a new ID."""
        original = await self.strategies_repo.get_by_id(strategy_id, user_id=user_id)
        if not original:
            return None
        clone_data = {
            "name": f"{original['name']} (copy)",
            "symbol": original.get("symbol", "HBAR/USDT"),
            "description": original.get("description", ""),
            "entry_rules": original.get("entry_rules", {}),
            "exit_rules": original.get("exit_rules", {}),
            "position_sizing": original.get("position_sizing", {}),
            "max_trades_per_day": original.get("max_trades_per_day", 5),
        }
        return await self.create_strategy(user_id, clone_data)

    # ── Signal Evaluation ────────────────────────────────────

    async def evaluate_strategy(self, strategy_id: str, user_id: str) -> dict | None:
        """
        Evaluate a strategy's entry conditions against current market data.
        Returns a signal dict if all entry conditions are met, else None.
        """
        strategy = await self.strategies_repo.get_by_id(strategy_id, user_id=user_id)
        if not strategy or strategy.get("status") != "active":
            return None

        symbol = strategy.get("symbol", "HBAR/USDT")
        entry_rules = strategy.get("entry_rules", {})

        # ── Fetch latest market data ──────────────────────────
        candles = await self.market_repo.get_candles(symbol=symbol, timeframe="1h", limit=100)
        if not candles or len(candles) < 35:
            logger.warning("Not enough candles for strategy %s (%s): got %d",
                           strategy_id, symbol, len(candles) if candles else 0)
            return None

        # Candles come in DESC order from the repo; reverse for indicator math
        candles = list(reversed(candles))
        closes = [c["close"] for c in candles]
        current_price = closes[-1]

        # ── Compute indicators ────────────────────────────────
        rsi = compute_rsi(closes)
        macd_data = compute_macd(closes)
        bb_data = compute_bollinger(closes)

        # ── Evaluate entry conditions ─────────────────────────
        conditions_met: list[bool] = []
        reasons: list[str] = []

        # RSI condition
        rsi_oversold = entry_rules.get("rsi_oversold", 30)
        rsi_overbought = entry_rules.get("rsi_overbought", 70)
        if rsi is not None:
            if rsi < rsi_oversold:
                conditions_met.append(True)
                reasons.append(f"RSI oversold ({rsi:.1f} < {rsi_oversold})")
            elif rsi > rsi_overbought:
                conditions_met.append(True)
                reasons.append(f"RSI overbought ({rsi:.1f} > {rsi_overbought})")
            else:
                conditions_met.append(False)

        # MACD condition
        macd_line = macd_data.get("macd_line")
        macd_signal = macd_data.get("macd_signal")
        if macd_line is not None and macd_signal is not None:
            if macd_line > macd_signal:
                conditions_met.append(True)
                reasons.append("MACD bullish crossover")
            else:
                conditions_met.append(False)

        # Bollinger Bands condition
        bb_pct_b = bb_data.get("bb_percent_b")
        if bb_pct_b is not None:
            if bb_pct_b < 0.05:
                conditions_met.append(True)
                reasons.append(f"Price near lower Bollinger Band (%B={bb_pct_b:.2f})")
            elif bb_pct_b > 0.95:
                conditions_met.append(True)
                reasons.append(f"Price near upper Bollinger Band (%B={bb_pct_b:.2f})")
            else:
                conditions_met.append(False)

        # No conditions triggered → no signal
        if not any(conditions_met):
            return None

        # ── Determine direction ───────────────────────────────
        bullish_signals = 0
        bearish_signals = 0
        if rsi is not None and rsi < rsi_oversold:
            bullish_signals += 1
        if rsi is not None and rsi > rsi_overbought:
            bearish_signals += 1
        if macd_line is not None and macd_signal is not None and macd_line > macd_signal:
            bullish_signals += 1
        elif macd_line is not None and macd_signal is not None:
            bearish_signals += 1
        if bb_pct_b is not None and bb_pct_b < 0.05:
            bullish_signals += 1
        if bb_pct_b is not None and bb_pct_b > 0.95:
            bearish_signals += 1

        direction = "buy" if bullish_signals >= bearish_signals else "sell"

        # ── Calculate stop loss and take profit ───────────────
        exit_rules = strategy.get("exit_rules", {"take_profit_pct": 5.0, "stop_loss_pct": 2.0})
        tp_pct = exit_rules.get("take_profit_pct", 5.0) / 100
        sl_pct = exit_rules.get("stop_loss_pct", 2.0) / 100

        if direction == "buy":
            stop_loss = current_price * (1 - sl_pct)
            take_profit = current_price * (1 + tp_pct)
        else:
            stop_loss = current_price * (1 + sl_pct)
            take_profit = current_price * (1 - tp_pct)

        signal_id = f"sig_{uuid.uuid4().hex[:8]}"

        signal = {
            "signal_id": signal_id,
            "strategy_id": strategy_id,
            "user_id": strategy.get("user_id", "default"),
            "symbol": symbol,
            "direction": direction,
            "entry_price": current_price,
            "stop_loss": round(stop_loss, 6),
            "take_profit": round(take_profit, 6),
            "confidence": round(len([c for c in conditions_met if c]) / max(len(conditions_met), 1), 2),
            "triggered_at": datetime.now(timezone.utc),
            "status": "pending",
            "reasons": reasons,
        }

        await self.signals_repo.create_signal(signal)

        # Update strategy stats
        stats = strategy.get("stats", {})
        stats["total_signals"] = stats.get("total_signals", 0) + 1
        await self.strategies_repo.update_strategy(
            strategy_id,
            {"stats": stats},
            user_id=strategy.get("user_id"),
        )

        logger.info("🎯 Signal %s generated for strategy %s: %s %s at %.6f",
                     signal_id, strategy_id, direction, symbol, current_price)
        signal.pop("_id", None)
        return signal

    async def confirm_signal(self, signal_id: str, user_id: str, confirm: bool) -> dict | None:
        """User confirms or skips a signal."""
        signal = await self.signals_repo.get_by_id(signal_id, user_id=user_id)
        if not signal:
            return None

        new_status = "confirmed" if confirm else "skipped"
        update = {
            "status": new_status,
            "confirmed_at": datetime.now(timezone.utc) if confirm else None,
        }
        await self.signals_repo.update_signal(signal_id, update, user_id=user_id)

        # Update strategy stats
        strategy = await self.strategies_repo.get_by_id(signal["strategy_id"], user_id=user_id)
        if strategy:
            stats = strategy.get("stats", {})
            if confirm:
                stats["confirmed_signals"] = stats.get("confirmed_signals", 0) + 1
            else:
                stats["skipped_signals"] = stats.get("skipped_signals", 0) + 1
            await self.strategies_repo.update_strategy(
                signal["strategy_id"],
                {"stats": stats},
                user_id=user_id,
            )

        signal.update(update)
        return signal

    async def list_signals(self, strategy_id: str | None = None, user_id: str = "default", **kwargs) -> list[dict]:
        return await self.signals_repo.list_signals(strategy_id=strategy_id, user_id=user_id, **kwargs)

    async def evaluate_all_active(self) -> list[dict]:
        """Evaluate all active strategies. Called by the scheduler."""
        strategies = await self.strategies_repo.get_active_strategies()
        signals = []
        for strat in strategies:
            try:
                signal = await self.evaluate_strategy(
                    strat["strategy_id"],
                    user_id=strat.get("user_id", "default"),
                )
                if signal:
                    signals.append(signal)
            except Exception as exc:
                logger.error("Strategy %s evaluation failed: %s", strat["strategy_id"], exc)
        return signals

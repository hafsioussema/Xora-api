"""
Strategy Engine Service
CRUD operations + signal evaluation for user-defined trading strategies.
"""
import logging
import uuid
from datetime import datetime, timezone, timedelta
from typing import Any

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
        self.sandbox_portfolios = db["sandbox_portfolios"]

    async def _get_trade_stats_map(self, user_id: str, strategy_ids: list[str]) -> dict[str, dict[str, Any]]:
        if not strategy_ids:
            return {}
        pipeline = [
            {"$match": {"user_id": user_id}},
            {"$unwind": "$trades"},
            {"$match": {"trades.action": "sell", "trades.strategy_allocations": {"$exists": True, "$ne": []}}},
            {"$unwind": "$trades.strategy_allocations"},
            {"$match": {"trades.strategy_allocations.strategy_id": {"$in": strategy_ids}}},
            {"$group": {
                "_id": "$trades.strategy_allocations.strategy_id",
                "closed_trades": {"$sum": 1},
                "win_count": {"$sum": {"$cond": [{"$gt": ["$trades.strategy_allocations.realized_pnl", 0]}, 1, 0]}},
                "loss_count": {"$sum": {"$cond": [{"$lt": ["$trades.strategy_allocations.realized_pnl", 0]}, 1, 0]}},
                "total_pnl": {"$sum": {"$ifNull": ["$trades.strategy_allocations.realized_pnl", 0]}},
            }},
        ]
        rows = await self.sandbox_portfolios.aggregate(pipeline).to_list(length=None)
        return {
            str(row["_id"]): {
                "closed_trades": int(row.get("closed_trades", 0) or 0),
                "win_count": int(row.get("win_count", 0) or 0),
                "loss_count": int(row.get("loss_count", 0) or 0),
                "total_pnl": float(row.get("total_pnl", 0.0) or 0.0),
            }
            for row in rows
            if row.get("_id")
        }

    async def _decorate_strategy(
        self,
        strategy: dict | None,
        user_id: str,
        trade_stats_map: dict[str, dict[str, Any]] | None = None,
    ) -> dict | None:
        if not strategy:
            return None
        signal_stats = await self.signals_repo.get_strategy_stats(strategy["strategy_id"])
        trade_stats = (trade_stats_map or {}).get(strategy["strategy_id"], {})
        base_stats = strategy.get("stats", {}) or {}
        strategy["stats"] = {
            **base_stats,
            "total_signals": int(signal_stats.get("total_signals", base_stats.get("total_signals", 0)) or 0),
            "confirmed_signals": int(signal_stats.get("confirmed", base_stats.get("confirmed_signals", 0)) or 0),
            "skipped_signals": int(signal_stats.get("skipped", base_stats.get("skipped_signals", 0)) or 0),
            "pending_signals": int(signal_stats.get("pending", 0) or 0),
            "closed_trades": int(trade_stats.get("closed_trades", 0) or 0),
            "win_count": int(trade_stats.get("win_count", 0) or 0),
            "loss_count": int(trade_stats.get("loss_count", 0) or 0),
            "total_pnl": round(float(trade_stats.get("total_pnl", 0.0) or 0.0), 2),
        }
        return strategy

    async def _get_portfolio_value(self, user_id: str) -> float:
        portfolio = await self.sandbox_portfolios.find_one({"user_id": user_id})
        if not portfolio:
            return 0.0

        usdt_balance = float(portfolio.get("usdt_balance", 0.0) or 0.0)
        positions_value = 0.0
        positions = portfolio.get("positions", {}) or {}
        for position in positions.values():
            amount = float(position.get("amount", 0.0) or 0.0)
            avg_price = float(position.get("avg_price", 0.0) or 0.0)
            positions_value += amount * avg_price

        return usdt_balance + positions_value

    async def _build_signal_sizing(self, strategy: dict, current_price: float) -> dict[str, float]:
        position_sizing = strategy.get("position_sizing", {}) or {}
        method = str(position_sizing.get("method", "percent") or "percent").lower()
        user_id = strategy.get("user_id", "default")
        portfolio_value = await self._get_portfolio_value(user_id)

        if method == "fixed":
            risk_amount_usd = float(position_sizing.get("fixed_amount", 0.0) or 0.0)
        else:
            risk_percent = float(position_sizing.get("risk_percent", 0.0) or 0.0)
            risk_amount_usd = portfolio_value * (risk_percent / 100.0)

        suggested_qty = (risk_amount_usd / current_price) if current_price > 0 else 0.0
        return {
            "risk_amount_usd": round(risk_amount_usd, 2),
            "suggested_qty": round(suggested_qty, 8),
        }

    async def get_signal_consensus(
        self,
        user_id: str,
        symbol: str,
        timeframe: str,
        lookback_minutes: int = 180,
        limit: int = 200,
    ) -> dict:
        now = datetime.now(timezone.utc)
        since = now - timedelta(minutes=max(1, int(lookback_minutes)))
        rows = await self.signals_repo.find_many(
            query={
                "user_id": user_id,
                "symbol": symbol,
                "timeframe": timeframe,
                "status": {"$in": ["pending", "confirmed"]},
                "triggered_at": {"$gte": since},
            },
            sort=[("triggered_at", -1)],
            limit=max(1, int(limit)),
        )

        if not rows:
            return {
                "feature": "strategy_consensus",
                "status": "no_signals",
                "symbol": symbol,
                "timeframe": timeframe,
                "signal_count": 0,
                "confirmed_count": 0,
                "pending_count": 0,
                "consensus_direction": "neutral",
                "consensus_strength": 0.0,
                "net_score": 0.0,
                "lookback_minutes": max(1, int(lookback_minutes)),
            }

        long_weight = 0.0
        short_weight = 0.0
        confirmed_count = 0
        pending_count = 0

        for row in rows:
            status = str(row.get("status") or "pending")
            if status == "confirmed":
                confirmed_count += 1
            elif status == "pending":
                pending_count += 1

            direction = str(row.get("direction") or "").lower()
            confidence = float(row.get("confidence", 0.0) or 0.0)
            weight = max(0.0, min(1.0, confidence))
            if direction == "long":
                long_weight += weight
            elif direction == "short":
                short_weight += weight

        total_weight = long_weight + short_weight
        if total_weight <= 0:
            return {
                "feature": "strategy_consensus",
                "status": "insufficient_directional_weight",
                "symbol": symbol,
                "timeframe": timeframe,
                "signal_count": len(rows),
                "confirmed_count": confirmed_count,
                "pending_count": pending_count,
                "consensus_direction": "neutral",
                "consensus_strength": 0.0,
                "net_score": 0.0,
                "lookback_minutes": max(1, int(lookback_minutes)),
            }

        net_score = (long_weight - short_weight) / total_weight
        consensus_strength = abs(net_score)
        if net_score > 0.05:
            consensus_direction = "long"
        elif net_score < -0.05:
            consensus_direction = "short"
        else:
            consensus_direction = "neutral"

        return {
            "feature": "strategy_consensus",
            "status": "ok",
            "symbol": symbol,
            "timeframe": timeframe,
            "signal_count": len(rows),
            "confirmed_count": confirmed_count,
            "pending_count": pending_count,
            "long_weight": round(long_weight, 4),
            "short_weight": round(short_weight, 4),
            "consensus_direction": consensus_direction,
            "consensus_strength": round(consensus_strength, 4),
            "net_score": round(net_score, 4),
            "lookback_minutes": max(1, int(lookback_minutes)),
        }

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
            "timeframe": data.get("timeframe", "1h"),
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
        return await self._decorate_strategy(doc, user_id)

    async def get_strategy(self, strategy_id: str, user_id: str) -> dict | None:
        strategy = await self.strategies_repo.get_by_id(strategy_id, user_id=user_id)
        trade_stats_map = await self._get_trade_stats_map(user_id, [strategy_id] if strategy else [])
        return await self._decorate_strategy(strategy, user_id, trade_stats_map)

    async def list_strategies(self, user_id: str = "default", **kwargs) -> list[dict]:
        strategies = await self.strategies_repo.list_strategies(user_id=user_id, **kwargs)
        trade_stats_map = await self._get_trade_stats_map(
            user_id,
            [strategy["strategy_id"] for strategy in strategies if strategy.get("strategy_id")],
        )
        decorated: list[dict] = []
        for strategy in strategies:
            item = await self._decorate_strategy(strategy, user_id, trade_stats_map)
            if item:
                decorated.append(item)
        return decorated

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
        return await self.get_strategy(strategy_id, user_id=user_id)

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
            "timeframe": original.get("timeframe", "1h"),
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
        timeframe = strategy.get("timeframe", "1h")
        entry_rules = strategy.get("entry_rules", {}) or {}
        exit_rules = strategy.get("exit_rules", {}) or {}
        position_sizing = strategy.get("position_sizing", {}) or {}

        candles = await self.market_repo.get_candles(symbol, timeframe, limit=120)
        if not candles or len(candles) < 40:
            logger.info("No signal for %s: insufficient candles (%d)", strategy_id, len(candles) if candles else 0)
            return None

        candles = list(reversed(candles))
        closes = [float(c.get("close", 0.0) or 0.0) for c in candles]
        highs = [float(c.get("high", c.get("close", 0.0)) or 0.0) for c in candles]
        lows = [float(c.get("low", c.get("close", 0.0)) or 0.0) for c in candles]
        volumes = [float(c.get("volume", 0.0) or 0.0) for c in candles]

        current_price = closes[-1]
        if current_price <= 0:
            return None

        rsi_val = compute_rsi(closes)
        macd_vals = compute_macd(closes)
        bb_vals = compute_bollinger(closes)
        vol_vals = compute_volume_features(volumes)
        atr_val = compute_atr(highs, lows, closes)

        conditions_met: list[bool] = []
        reasons: list[str] = []
        bullish_votes = 0
        bearish_votes = 0

        rsi_oversold = entry_rules.get("rsi_oversold")
        if rsi_oversold is not None and rsi_val is not None:
            cond = rsi_val < float(rsi_oversold)
            conditions_met.append(cond)
            reasons.append(f"RSI {rsi_val:.1f} < {float(rsi_oversold):.1f}" if cond else f"RSI not oversold ({rsi_val:.1f})")
            bullish_votes += 1 if cond else 0

        rsi_overbought = entry_rules.get("rsi_overbought")
        if rsi_overbought is not None and rsi_val is not None:
            cond = rsi_val > float(rsi_overbought)
            conditions_met.append(cond)
            reasons.append(f"RSI {rsi_val:.1f} > {float(rsi_overbought):.1f}" if cond else f"RSI not overbought ({rsi_val:.1f})")
            bearish_votes += 1 if cond else 0

        macd_hist = macd_vals.get("macd_histogram") if macd_vals else None
        if entry_rules.get("macd_positive") is True and macd_hist is not None:
            cond = macd_hist > 0
            conditions_met.append(cond)
            reasons.append("MACD histogram positive" if cond else "MACD histogram not positive")
            bullish_votes += 1 if cond else 0

        if entry_rules.get("macd_negative") is True and macd_hist is not None:
            cond = macd_hist < 0
            conditions_met.append(cond)
            reasons.append("MACD histogram negative" if cond else "MACD histogram not negative")
            bearish_votes += 1 if cond else 0

        price_above_sma = entry_rules.get("price_above_sma")
        if price_above_sma:
            period = max(2, int(price_above_sma))
            if len(closes) >= period:
                sma = sum(closes[-period:]) / period
                cond = current_price > sma
                conditions_met.append(cond)
                reasons.append(f"Price above SMA{period}" if cond else f"Price below SMA{period}")
                bullish_votes += 1 if cond else 0

        price_below_sma = entry_rules.get("price_below_sma")
        if price_below_sma:
            period = max(2, int(price_below_sma))
            if len(closes) >= period:
                sma = sum(closes[-period:]) / period
                cond = current_price < sma
                conditions_met.append(cond)
                reasons.append(f"Price below SMA{period}" if cond else f"Price above SMA{period}")
                bearish_votes += 1 if cond else 0

        volume_spike = entry_rules.get("volume_spike")
        if volume_spike is not None:
            ratio = float(vol_vals.get("volume_ratio") or 0.0)
            cond = ratio >= float(volume_spike)
            conditions_met.append(cond)
            reasons.append(f"Volume spike {ratio:.2f}x >= {float(volume_spike):.2f}x" if cond else f"Volume {ratio:.2f}x below spike threshold")

        # If no explicit rule exists, avoid firing synthetic signals.
        if not conditions_met or not all(conditions_met):
            return None

        if bearish_votes > bullish_votes:
            direction = "short"
        else:
            direction = "long"

        stop_loss_pct = float(exit_rules.get("stop_loss_pct", 2.0) or 2.0)
        take_profit_pct = float(exit_rules.get("take_profit_pct", 5.0) or 5.0)

        if atr_val and atr_val > 0:
            atr_pct = (atr_val / current_price) * 100
            stop_loss_pct = max(stop_loss_pct, min(atr_pct * 1.5, 10.0))

        if direction == "long":
            stop_loss = current_price * (1 - stop_loss_pct / 100.0)
            take_profit = current_price * (1 + take_profit_pct / 100.0)
        else:
            stop_loss = current_price * (1 + stop_loss_pct / 100.0)
            take_profit = current_price * (1 - take_profit_pct / 100.0)

        signal_id = f"sig_{uuid.uuid4().hex[:8]}"
        sizing = await self._build_signal_sizing(strategy, current_price)
        signal = {
            "signal_id": signal_id,
            "strategy_id": strategy_id,
            "user_id": strategy.get("user_id", "default"),
            "symbol": symbol,
            "direction": direction,
            "entry_price": current_price,
            "suggested_qty": sizing["suggested_qty"],
            "risk_amount_usd": sizing["risk_amount_usd"],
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

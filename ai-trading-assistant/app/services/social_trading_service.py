"""
Social Trading Service — AI-Verified signal publishing, copy trading,
leaderboard, and publisher reward logic.
"""
import structlog
import math
from datetime import datetime, timezone
from uuid import uuid4

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.social_trading_repo import (
    TraderProfileRepository,
    FollowRelationRepository,
    SocialSignalRepository,
    CopyTradeRepository,
)
from app.services.sandbox import SandboxService
from app.services.orchestrators import PredictionOrchestrator, RiskOrchestrator
from app.models.social_trading import (
    PCTT_FEE_TOTAL_PCT,
    PCTT_FEE_PLATFORM_PCT,
    PCTT_FEE_PUBLISHER_PCT,
)

logger = structlog.get_logger(__name__)

AI_SCORE_REJECT = 0.5
AI_SCORE_CAUTION = 0.7


class SocialTradingService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.profiles = TraderProfileRepository(db)
        self.follows = FollowRelationRepository(db)
        self.signals = SocialSignalRepository(db)
        self.copies = CopyTradeRepository(db)
        self.sandbox = SandboxService(db)
        self.prediction_orch = PredictionOrchestrator(db)
        self.risk_orch = RiskOrchestrator(db)

    # ─────────────────────────────────────────────────────────
    #  Trader Profile
    # ─────────────────────────────────────────────────────────

    async def get_or_create_profile(self, user_id: str) -> dict:
        profile = await self.profiles.get_by_user_id(user_id)
        if profile:
            return profile
        default = {
            "user_id": user_id,
            "display_name": f"Trader-{user_id[:8]}",
            "bio": "",
            "avatar_url": "",
            "is_public": False,
            "stats": {
                "total_signals": 0,
                "verified_signals": 0,
                "win_count": 0,
                "loss_count": 0,
                "win_rate": 0.0,
                "total_pnl": 0.0,
                "sharpe_ratio": 0.0,
                "max_drawdown": 0.0,
                "avg_ai_score": 0.0,
            },
            "total_rewards_earned": 0.0,
            "follower_count": 0,
            "created_at": datetime.now(timezone.utc),
            "updated_at": datetime.now(timezone.utc),
        }
        await self.profiles.upsert_profile(user_id, default)
        return default

    async def update_profile(self, user_id: str, data: dict) -> dict:
        await self.profiles.upsert_profile(user_id, data)
        return await self.get_or_create_profile(user_id)

    # ─────────────────────────────────────────────────────────
    #  Follow / Unfollow
    # ─────────────────────────────────────────────────────────

    async def follow_trader(self, follower_id: str, trader_id: str) -> dict:
        if follower_id == trader_id:
            return {"error": "Cannot follow yourself"}
        profile = await self.profiles.get_by_user_id(trader_id)
        if not profile or not profile.get("is_public"):
            return {"error": "Trader not found or profile is private"}
        existing = await self.follows.get_relation(follower_id, trader_id)
        if existing:
            return {"status": "already_following", "trader_id": trader_id}
        await self.follows.follow(follower_id, trader_id)
        await self.profiles.increment_follower_count(trader_id, 1)
        return {"status": "following", "trader_id": trader_id}

    async def unfollow_trader(self, follower_id: str, trader_id: str) -> dict:
        deleted = await self.follows.unfollow(follower_id, trader_id)
        if deleted:
            await self.profiles.increment_follower_count(trader_id, -1)
            return {"status": "unfollowed", "trader_id": trader_id}
        return {"status": "not_following", "trader_id": trader_id}

    async def update_copy_settings(
        self, follower_id: str, trader_id: str, copy_enabled: bool, settings: dict
    ) -> dict:
        relation = await self.follows.get_relation(follower_id, trader_id)
        if not relation:
            return {"error": "Not following this trader"}
        await self.follows.update_copy_settings(
            follower_id, trader_id, copy_enabled, settings
        )
        return {"status": "updated", "copy_enabled": copy_enabled}

    async def get_following(self, user_id: str) -> list[dict]:
        relations = await self.follows.get_following(user_id)
        for rel in relations:
            profile = await self.profiles.get_by_user_id(rel["trader_id"])
            if profile:
                profile.pop("_id", None)
                rel["trader"] = profile
        return relations

    async def get_followers(self, user_id: str) -> list[dict]:
        relations = await self.follows.get_followers(user_id)
        for rel in relations:
            profile = await self.profiles.get_by_user_id(rel["follower_id"])
            if profile:
                profile.pop("_id", None)
                rel["follower"] = profile
        return relations

    # ─────────────────────────────────────────────────────────
    #  AI-Verified Signal Publishing
    # ─────────────────────────────────────────────────────────

    async def publish_signal(self, user_id: str, signal_data: dict) -> dict:
        """Publish a signal after AI verification."""
        profile = await self.get_or_create_profile(user_id)
        if not profile.get("is_public"):
            return {"error": "You must enable your public profile before publishing signals"}

        symbol = signal_data.get("symbol", "HBAR/USDT")
        timeframe = signal_data.get("timeframe", "1h")
        direction = signal_data.get("direction", "long")

        # ── AI Verification ──
        ai_score, ai_analysis, source_decision_id = await self._verify_with_ai(
            symbol, timeframe, direction
        )

        if ai_score < AI_SCORE_REJECT:
            ai_verdict = "rejected"
        elif ai_score < AI_SCORE_CAUTION:
            ai_verdict = "caution"
        else:
            ai_verdict = "confirmed"

        if ai_verdict == "rejected":
            return {
                "status": "rejected",
                "ai_score": round(ai_score, 3),
                "ai_verdict": ai_verdict,
                "ai_analysis": ai_analysis,
                "message": "Signal rejected — AI analysis contradicts your thesis.",
            }

        signal_id = str(uuid4())
        signal_doc = {
            "signal_id": signal_id,
            "trader_id": user_id,
            "symbol": symbol,
            "timeframe": timeframe,
            "direction": direction,
            "entry_price": signal_data.get("entry_price", 0),
            "stop_loss": signal_data.get("stop_loss", 0),
            "take_profit": signal_data.get("take_profit", 0),
            "reasoning": signal_data.get("reasoning", ""),
            "ai_score": round(ai_score, 3),
            "ai_verdict": ai_verdict,
            "ai_analysis": ai_analysis,
            "source_decision_id": source_decision_id,
            "status": "open",
            "exit_price": 0.0,
            "pnl": 0.0,
            "published_at": datetime.now(timezone.utc),
            "closed_at": None,
        }
        await self.signals.create_signal(signal_doc)

        # Auto-copy for followers
        copies_executed = await self._auto_copy_for_followers(signal_doc)

        return {
            "status": "published",
            "signal_id": signal_id,
            "ai_score": round(ai_score, 3),
            "ai_verdict": ai_verdict,
            "ai_analysis": ai_analysis,
            "copies_executed": copies_executed,
        }

    async def _verify_with_ai(
        self, symbol: str, timeframe: str, direction: str
    ) -> tuple[float, str, str]:
        """Run the signal through the AI Decision Engine."""
        ai_score = 0.0
        analysis_parts: list[str] = []
        source_id = ""

        try:
            prediction = await self.prediction_orch.predict(symbol, timeframe)
            if prediction:
                pred_direction = prediction.get("direction", "")
                pred_confidence = float(prediction.get("confidence", 0))
                source_id = prediction.get("signal_id", "")

                direction_match = (
                    (direction == "long" and pred_direction in ("up", "bullish", "long"))
                    or (direction == "short" and pred_direction in ("down", "bearish", "short"))
                )
                if direction_match:
                    ai_score += pred_confidence * 0.6
                    analysis_parts.append(
                        f"Prediction aligns with {direction} thesis (confidence: {pred_confidence:.0%})"
                    )
                else:
                    ai_score += (1 - pred_confidence) * 0.3
                    analysis_parts.append(
                        f"Prediction contradicts {direction} thesis (AI sees {pred_direction}, conf: {pred_confidence:.0%})"
                    )
        except Exception as exc:
            logger.warning("Prediction check failed for signal verification", error=str(exc))
            analysis_parts.append("Prediction unavailable — partial score applied")
            ai_score += 0.3

        try:
            risk = await self.risk_orch.evaluate(symbol, timeframe)
            if risk:
                risk_level = risk.get("risk_level", "medium")
                if risk_level == "low":
                    ai_score += 0.3
                    analysis_parts.append("Risk level: LOW ✅")
                elif risk_level == "medium":
                    ai_score += 0.15
                    analysis_parts.append("Risk level: MEDIUM ⚠️")
                else:
                    ai_score += 0.0
                    analysis_parts.append("Risk level: HIGH ❌")
        except Exception as exc:
            logger.warning("Risk check failed for signal verification", error=str(exc))
            analysis_parts.append("Risk assessment unavailable")
            ai_score += 0.1

        ai_score = min(ai_score, 1.0)
        ai_analysis = " | ".join(analysis_parts) if analysis_parts else "No analysis available"
        return ai_score, ai_analysis, source_id

    # ─────────────────────────────────────────────────────────
    #  Auto Copy-Trading
    # ─────────────────────────────────────────────────────────

    async def _auto_copy_for_followers(self, signal: dict) -> int:
        """Execute copy trades for followers with copy_enabled."""
        followers = await self.follows.get_copy_followers(signal["trader_id"])
        copies = 0

        for relation in followers:
            try:
                settings = relation.get("copy_settings", {})
                min_ai = settings.get("min_ai_score", 0.5)
                symbols_filter = settings.get("symbols_filter", [])
                max_size = settings.get("max_trade_size", 1000.0)

                if signal["ai_score"] < min_ai:
                    continue
                if symbols_filter and signal["symbol"] not in symbols_filter:
                    continue

                follower_id = relation["follower_id"]
                action = "buy" if signal["direction"] == "long" else "sell"

                amount = min(max_size / signal["entry_price"], max_size) if signal["entry_price"] > 0 else 0
                if amount <= 0:
                    continue

                trade_result = await self.sandbox.execute_trade(
                    signal["symbol"], action, amount, follower_id
                )
                if trade_result and trade_result.get("status") == "success":
                    copy_doc = {
                        "copy_id": str(uuid4()),
                        "signal_id": signal["signal_id"],
                        "follower_id": follower_id,
                        "trader_id": signal["trader_id"],
                        "symbol": signal["symbol"],
                        "direction": signal["direction"],
                        "amount": amount,
                        "entry_price": trade_result.get("price", signal["entry_price"]),
                        "exit_price": 0.0,
                        "pnl": 0.0,
                        "pctt_fee_total": 0.0,
                        "pctt_fee_platform": 0.0,
                        "pctt_fee_publisher": 0.0,
                        "status": "open",
                        "executed_at": datetime.now(timezone.utc),
                        "closed_at": None,
                    }
                    await self.copies.create_copy(copy_doc)
                    copies += 1
            except Exception as exc:
                logger.error("Copy trade failed", follower=relation.get("follower_id"), error=str(exc))

        return copies

    # ─────────────────────────────────────────────────────────
    #  Close Signal & Calculate Rewards
    # ─────────────────────────────────────────────────────────

    async def close_signal(self, trader_id: str, signal_id: str, exit_price: float) -> dict:
        signal = await self.signals.get_signal(signal_id)
        if not signal:
            return {"error": "Signal not found"}
        if signal["trader_id"] != trader_id:
            return {"error": "Not your signal"}
        if signal["status"] == "closed":
            return {"error": "Signal already closed"}

        # Calculate trader PnL
        if signal["direction"] == "long":
            pnl = exit_price - signal["entry_price"]
        else:
            pnl = signal["entry_price"] - exit_price

        await self.signals.close_signal(signal_id, exit_price, pnl)

        # Close all copy trades and calculate fees
        total_publisher_reward = await self._close_copy_trades(signal_id, exit_price, signal)

        if total_publisher_reward > 0:
            await self.profiles.add_reward(trader_id, total_publisher_reward)

        # Recalculate stats
        await self._recalculate_stats(trader_id)

        return {
            "status": "closed",
            "signal_id": signal_id,
            "exit_price": exit_price,
            "pnl": round(pnl, 4),
            "publisher_reward": round(total_publisher_reward, 4),
        }

    async def _close_copy_trades(self, signal_id: str, exit_price: float, signal: dict) -> float:
        """Close all copy trades for a signal and calculate PCTT fees."""
        open_copies = await self.copies.get_open_copies(signal_id)
        total_publisher_reward = 0.0

        for copy in open_copies:
            try:
                if signal["direction"] == "long":
                    copy_pnl = (exit_price - copy["entry_price"]) * copy["amount"]
                else:
                    copy_pnl = (copy["entry_price"] - exit_price) * copy["amount"]

                fee_total = 0.0
                fee_platform = 0.0
                fee_publisher = 0.0

                if copy_pnl > 0:
                    fee_total = copy_pnl * (PCTT_FEE_TOTAL_PCT / 100.0)
                    fee_platform = copy_pnl * (PCTT_FEE_PLATFORM_PCT / 100.0)
                    fee_publisher = copy_pnl * (PCTT_FEE_PUBLISHER_PCT / 100.0)
                    total_publisher_reward += fee_publisher

                await self.copies.close_copy(copy["copy_id"], {
                    "status": "closed",
                    "exit_price": exit_price,
                    "pnl": round(copy_pnl, 4),
                    "pctt_fee_total": round(fee_total, 4),
                    "pctt_fee_platform": round(fee_platform, 4),
                    "pctt_fee_publisher": round(fee_publisher, 4),
                    "closed_at": datetime.now(timezone.utc),
                })

                # Execute the exit trade in follower's sandbox
                exit_action = "sell" if signal["direction"] == "long" else "buy"
                await self.sandbox.execute_trade(
                    copy["symbol"], exit_action, copy["amount"], copy["follower_id"]
                )
            except Exception as exc:
                logger.error("Failed to close copy trade", copy_id=copy.get("copy_id"), error=str(exc))

        return total_publisher_reward

    # ─────────────────────────────────────────────────────────
    #  Stats Recalculation
    # ─────────────────────────────────────────────────────────

    async def _recalculate_stats(self, user_id: str) -> None:
        """Recalculate trader stats from signal history."""
        closed = await self.signals.get_closed_signals(user_id)
        all_signals = await self.signals.get_trader_signals(user_id)

        total = len(all_signals)
        verified = sum(1 for s in all_signals if s.get("ai_verdict") in ("confirmed", "caution"))
        wins = sum(1 for s in closed if s.get("pnl", 0) > 0)
        losses = sum(1 for s in closed if s.get("pnl", 0) < 0)
        closed_count = len(closed)
        total_pnl = sum(s.get("pnl", 0) for s in closed)
        win_rate = wins / closed_count if closed_count > 0 else 0.0

        pnl_list = [s.get("pnl", 0) for s in closed]
        avg_ai = sum(s.get("ai_score", 0) for s in all_signals) / total if total else 0.0

        sharpe = 0.0
        if len(pnl_list) >= 2:
            mean_pnl = sum(pnl_list) / len(pnl_list)
            variance = sum((p - mean_pnl) ** 2 for p in pnl_list) / (len(pnl_list) - 1)
            std_pnl = math.sqrt(variance) if variance > 0 else 0
            sharpe = (mean_pnl / std_pnl) if std_pnl > 0 else 0.0

        max_dd = 0.0
        peak = 0.0
        cumulative = 0.0
        for p in pnl_list:
            cumulative += p
            if cumulative > peak:
                peak = cumulative
            dd = peak - cumulative
            if dd > max_dd:
                max_dd = dd

        stats = {
            "total_signals": total,
            "verified_signals": verified,
            "win_count": wins,
            "loss_count": losses,
            "win_rate": round(win_rate, 4),
            "total_pnl": round(total_pnl, 4),
            "sharpe_ratio": round(sharpe, 4),
            "max_drawdown": round(max_dd, 4),
            "avg_ai_score": round(avg_ai, 3),
        }
        await self.profiles.update_stats(user_id, stats)

    # ─────────────────────────────────────────────────────────
    #  Leaderboard & Feed
    # ─────────────────────────────────────────────────────────

    async def get_leaderboard(self, sort_by: str = "stats.sharpe_ratio", limit: int = 20) -> list[dict]:
        allowed_sorts = {
            "sharpe": "stats.sharpe_ratio",
            "win_rate": "stats.win_rate",
            "pnl": "stats.total_pnl",
            "ai_score": "stats.avg_ai_score",
            "followers": "follower_count",
        }
        sort_field = allowed_sorts.get(sort_by, "stats.sharpe_ratio")
        return await self.profiles.get_leaderboard(sort_field, limit)

    async def get_signal_feed(self, limit: int = 30) -> list[dict]:
        return await self.signals.get_feed(limit)

    async def get_copy_history(self, user_id: str, limit: int = 50) -> list[dict]:
        return await self.copies.get_follower_history(user_id, limit)

    async def get_rewards(self, user_id: str, limit: int = 50) -> list[dict]:
        return await self.copies.get_publisher_rewards(user_id, limit)

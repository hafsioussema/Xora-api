"""Behavior-based trader profile enrichment.

Triggered from sandbox trading milestones to recalibrate trader profile
based on observed behavior (risk, activity, market preferences).
"""
from __future__ import annotations

import hashlib
import hmac
import structlog
from datetime import datetime, timezone
from typing import Any

import httpx
from bson import ObjectId
from motor.motor_asyncio import AsyncIOMotorDatabase

from app.config import settings

logger = structlog.get_logger(__name__)

_DEFI_TOKENS = {"AAVE", "UNI", "SUSHI", "CRV", "MKR", "COMP", "LDO"}
_L2_TOKENS = {"ARB", "OP", "MATIC", "STRK", "IMX"}
_STABLECOINS = {"USDT", "USDC", "DAI", "FDUSD", "TUSD"}


class ProfileEnricherService:
    """Infers trader profile from sandbox behavior and syncs it to NestJS."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.trade_history = db["sandbox_trade_history"]
        self.users_collection = db["users"]

    async def sync_trade_count(self, user_id: str, trade_count: int) -> None:
        """Keep user's sandboxTradeCount aligned with sandbox summary."""
        if not user_id or user_id == "default":
            return

        user_query = self._user_query(user_id)
        if user_query is None:
            return

        try:
            await self.users_collection.update_one(
                user_query,
                {"$set": {"sandboxTradeCount": int(trade_count)}},
            )
        except Exception:
            logger.debug("sandbox_trade_count_sync_failed", exc_info=True)

    async def maybe_recalibrate(self, user_id: str, trade_count: int) -> bool:
        """Recalibrate profile every 10 sandbox trades (10, 20, 30...)."""
        if not user_id or user_id == "default":
            return False
        if trade_count < 10 or trade_count % 10 != 0:
            return False

        metrics = await self._build_behavior_metrics(user_id=user_id, trade_count=trade_count)
        if metrics is None:
            return False

        payload = {
            "userId": user_id,
            "sandboxTradeCount": trade_count,
            "traderLevel": metrics["traderLevel"],
            "preferredMarkets": metrics["preferredMarkets"],
            "riskTolerance": metrics["riskTolerance"],
            "behaviorProfile": {
                "analyzedAt": datetime.now(timezone.utc).isoformat(),
                "source": "sandbox_behavior_enricher",
                "symbolDiversity": metrics["symbolDiversity"],
                "winRate": metrics["winRate"],
                "avgPositionPct": metrics["avgPositionPct"],
                "sellTrades": metrics["sellTrades"],
            },
        }

        return await self._sync_behavior_profile(payload)

    async def _build_behavior_metrics(self, user_id: str, trade_count: int) -> dict[str, Any] | None:
        cursor = self.trade_history.find({"user_id": user_id}).sort("timestamp", -1).limit(min(200, trade_count))
        trades = await cursor.to_list(length=min(200, trade_count))
        if not trades:
            return None

        symbols: set[str] = set()
        notionals: list[float] = []
        sell_pnls: list[float] = []

        for trade in trades:
            symbol = str(trade.get("symbol") or "").upper()
            if symbol:
                symbols.add(symbol)

            notional = (
                trade.get("cost")
                or trade.get("revenue")
                or (float(trade.get("amount", 0) or 0) * float(trade.get("price", 0) or 0))
            )
            try:
                notional_value = float(notional or 0)
            except (TypeError, ValueError):
                notional_value = 0.0
            if notional_value > 0:
                notionals.append(notional_value)

            if str(trade.get("side") or "").lower() == "sell":
                try:
                    sell_pnls.append(float(trade.get("pnl", 0) or 0))
                except (TypeError, ValueError):
                    sell_pnls.append(0.0)

        symbol_diversity = len(symbols)
        avg_notional = (sum(notionals) / len(notionals)) if notionals else 0.0
        avg_position_pct = (avg_notional / 10000.0) * 100.0 if avg_notional > 0 else 0.0

        sell_trades = len(sell_pnls)
        if sell_trades > 0:
            wins = sum(1 for pnl in sell_pnls if pnl > 0)
            win_rate = wins / sell_trades
        else:
            win_rate = 0.5

        if avg_position_pct >= 18.0 or (sell_trades >= 6 and win_rate >= 0.62):
            risk_tolerance = "aggressive"
        elif avg_position_pct <= 7.0 or (sell_trades >= 6 and win_rate <= 0.42):
            risk_tolerance = "conservative"
        else:
            risk_tolerance = "medium"

        if trade_count >= 50 or symbol_diversity >= 6:
            trader_level = "expert"
        elif trade_count >= 20 or symbol_diversity >= 3:
            trader_level = "intermediate"
        else:
            trader_level = "beginner"

        preferred_markets = self._infer_markets(symbols)

        return {
            "traderLevel": trader_level,
            "riskTolerance": risk_tolerance,
            "preferredMarkets": preferred_markets,
            "symbolDiversity": symbol_diversity,
            "winRate": round(win_rate, 4),
            "avgPositionPct": round(avg_position_pct, 4),
            "sellTrades": sell_trades,
        }

    @staticmethod
    def _infer_markets(symbols: set[str]) -> list[str]:
        markets = {"crypto"}

        for symbol in symbols:
            base, quote = (symbol.split("/") + [""])[:2]
            if base in _DEFI_TOKENS:
                markets.add("defi")
            if base in _L2_TOKENS:
                markets.add("l2")
            if base in _STABLECOINS or quote in _STABLECOINS:
                markets.add("stablecoins")

        return sorted(markets)

    async def _sync_behavior_profile(self, payload: dict[str, Any]) -> bool:
        secret = (settings.wallet_analysis_internal_secret or "").strip()
        if not secret:
            logger.warning("profile_enricher_missing_secret")
            return False

        timestamp = str(int(datetime.now(timezone.utc).timestamp() * 1000))
        message = self._build_internal_message(timestamp=timestamp, payload=payload)
        signature = hmac.new(secret.encode("utf-8"), message.encode("utf-8"), hashlib.sha256).hexdigest()

        headers = {
            "x-internal-timestamp": timestamp,
            "x-internal-signature": signature,
        }

        try:
            async with httpx.AsyncClient(timeout=8.0) as client:
                response = await client.post(
                    settings.behavior_profile_sync_url,
                    json=payload,
                    headers=headers,
                )
                response.raise_for_status()
            return bool(response.json().get("updated", True))
        except Exception:
            logger.error("profile_enricher_sync_failed", exc_info=True)
            return False

    @staticmethod
    def _build_internal_message(timestamp: str, payload: dict[str, Any]) -> str:
        markets = ",".join(sorted([m.lower() for m in payload.get("preferredMarkets", [])]))
        behavior = payload.get("behaviorProfile") or {}
        return "|".join([
            timestamp,
            str(payload.get("userId", "")),
            str(payload.get("sandboxTradeCount", 0)),
            str(payload.get("traderLevel", "")),
            markets,
            str(payload.get("riskTolerance", "")),
            str(behavior.get("analyzedAt", "")),
            str(behavior.get("source", "")),
            str(behavior.get("symbolDiversity", 0)),
            str(behavior.get("winRate", 0)),
            str(behavior.get("avgPositionPct", 0)),
            str(behavior.get("sellTrades", 0)),
        ])

    @staticmethod
    def _user_query(user_id: str) -> dict[str, Any] | None:
        try:
            return {"_id": ObjectId(user_id)}
        except Exception:
            if user_id.strip():
                return {"_id": user_id}
            return None

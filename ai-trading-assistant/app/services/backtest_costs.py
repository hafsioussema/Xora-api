"""
Dynamic Cost Model for Backtesting
─────────────────────────────────────────────────────────────
Provides per-asset spread and slippage estimates based on
asset class, volatility, liquidity tier, and timeframe.

Usage:
    model = CostModel()
    costs = model.get_costs("BTC/USDT", timeframe="1h")
    # → {"spread_bps": 3.0, "slippage_bps": 2.0, "fee_bps": 10.0}
"""
from __future__ import annotations

import math
from dataclasses import dataclass


# ─────────────────────────────────────────────────────────────
#  Cost Profiles by Asset
# ─────────────────────────────────────────────────────────────

@dataclass
class AssetCostProfile:
    """Cost profile for a specific asset."""
    symbol: str
    base_spread_bps: float      # Typical spread in calm markets
    base_slippage_bps: float    # Typical slippage for moderate size
    liquidity_tier: int         # 1=high (BTC), 2=medium (ETH), 3=low (altcoins)
    volatility_multiplier: float = 1.0  # Higher = more volatile asset


# Pre-configured cost table — covers major crypto pairs
# Users can extend this via the API or config
_COST_TABLE: dict[str, AssetCostProfile] = {
    # Tier 1 — High liquidity
    "BTC/USDT":  AssetCostProfile("BTC/USDT",  base_spread_bps=2.0,  base_slippage_bps=1.0,  liquidity_tier=1, volatility_multiplier=1.0),
    "ETH/USDT":  AssetCostProfile("ETH/USDT",  base_spread_bps=2.5,  base_slippage_bps=1.5,  liquidity_tier=1, volatility_multiplier=1.1),
    "BNB/USDT":  AssetCostProfile("BNB/USDT",  base_spread_bps=3.0,  base_slippage_bps=2.0,  liquidity_tier=1, volatility_multiplier=1.1),

    # Tier 2 — Medium liquidity
    "SOL/USDT":  AssetCostProfile("SOL/USDT",  base_spread_bps=5.0,  base_slippage_bps=3.0,  liquidity_tier=2, volatility_multiplier=1.4),
    "ADA/USDT":  AssetCostProfile("ADA/USDT",  base_spread_bps=5.0,  base_slippage_bps=3.0,  liquidity_tier=2, volatility_multiplier=1.3),
    "XRP/USDT":  AssetCostProfile("XRP/USDT",  base_spread_bps=4.0,  base_slippage_bps=2.5,  liquidity_tier=2, volatility_multiplier=1.2),
    "DOGE/USDT": AssetCostProfile("DOGE/USDT", base_spread_bps=6.0,  base_slippage_bps=4.0,  liquidity_tier=2, volatility_multiplier=1.6),
    "AVAX/USDT": AssetCostProfile("AVAX/USDT", base_spread_bps=5.0,  base_slippage_bps=3.5,  liquidity_tier=2, volatility_multiplier=1.5),
    "DOT/USDT":  AssetCostProfile("DOT/USDT",  base_spread_bps=5.0,  base_slippage_bps=3.0,  liquidity_tier=2, volatility_multiplier=1.3),

    # Tier 3 — Low liquidity (altcoins)
    "HBAR/USDT": AssetCostProfile("HBAR/USDT", base_spread_bps=8.0,  base_slippage_bps=5.0,  liquidity_tier=3, volatility_multiplier=1.8),
    "ALGO/USDT": AssetCostProfile("ALGO/USDT", base_spread_bps=7.0,  base_slippage_bps=4.5,  liquidity_tier=3, volatility_multiplier=1.6),
    "MATIC/USDT":AssetCostProfile("MATIC/USDT",base_spread_bps=6.0,  base_slippage_bps=4.0,  liquidity_tier=3, volatility_multiplier=1.5),
    "FTM/USDT":  AssetCostProfile("FTM/USDT",  base_spread_bps=10.0, base_slippage_bps=6.0,  liquidity_tier=3, volatility_multiplier=2.0),
    "NEAR/USDT": AssetCostProfile("NEAR/USDT", base_spread_bps=7.0,  base_slippage_bps=4.5,  liquidity_tier=3, volatility_multiplier=1.7),
}

# Default fallback for unknown assets
_DEFAULT_PROFILE = AssetCostProfile(
    symbol="UNKNOWN",
    base_spread_bps=8.0,
    base_slippage_bps=5.0,
    liquidity_tier=3,
    volatility_multiplier=1.5,
)


# ─────────────────────────────────────────────────────────────
#  Timeframe Adjustments
# ─────────────────────────────────────────────────────────────

# Shorter timeframes → higher effective spread/slippage
# because the cost is a larger fraction of bar range
_TIMEFRAME_MULTIPLIER: dict[str, float] = {
    "1m":  2.0,
    "5m":  1.5,
    "15m": 1.2,
    "30m": 1.1,
    "1h":  1.0,
    "4h":  0.9,
    "1d":  0.8,
    "1w":  0.7,
}


# ─────────────────────────────────────────────────────────────
#  Cost Model
# ─────────────────────────────────────────────────────────────

class CostModel:
    """
    Dynamic cost model that provides per-asset spread, slippage,
    and fee estimates adjusted by timeframe and volatility.
    """

    def __init__(self, custom_profiles: dict[str, AssetCostProfile] | None = None):
        self._profiles = dict(_COST_TABLE)
        if custom_profiles:
            self._profiles.update(custom_profiles)

    def get_profile(self, symbol: str) -> AssetCostProfile:
        """Get cost profile for a symbol, falling back to default if unknown."""
        return self._profiles.get(symbol, _DEFAULT_PROFILE)

    def get_costs(
        self,
        symbol: str,
        timeframe: str = "1h",
        volatility_factor: float = 1.0,
        fee_bps: float = 10.0,
    ) -> dict[str, float]:
        """
        Compute dynamic costs for a symbol + timeframe.

        Parameters:
            symbol: Trading pair (e.g. "BTC/USDT")
            timeframe: Candle timeframe (e.g. "1h")
            volatility_factor: Current vol relative to baseline (1.0 = normal, 2.0 = double)
            fee_bps: Base trading fee in bps

        Returns dict with:
            spread_bps, slippage_bps, fee_bps, total_cost_bps
        """
        profile = self.get_profile(symbol)
        tf_mult = _TIMEFRAME_MULTIPLIER.get(timeframe, 1.0)

        # Scale by timeframe and volatility
        vol_adj = max(1.0, volatility_factor * profile.volatility_multiplier)
        spread = profile.base_spread_bps * tf_mult * vol_adj
        slippage = profile.base_slippage_bps * tf_mult * vol_adj

        return {
            "spread_bps": round(spread, 2),
            "slippage_bps": round(slippage, 2),
            "fee_bps": round(fee_bps, 2),
            "total_cost_bps": round(spread + slippage + fee_bps, 2),
            "liquidity_tier": profile.liquidity_tier,
            "symbol": symbol,
        }

    def estimate_volatility_factor(self, prices: list[dict]) -> float:
        """
        Estimate current volatility factor from recent price bars.

        Uses ATR-inspired calculation: average true range / average close.
        Returns ratio relative to a "normal" 2% daily vol baseline.
        """
        if len(prices) < 10:
            return 1.0

        # Use last 20 bars (or fewer)
        window = prices[-min(20, len(prices)):]
        ranges = []
        closes = []

        for bar in window:
            h = float(bar.get("high", 0) or 0)
            l = float(bar.get("low", 0) or 0)
            c = float(bar.get("close", 0) or 0)
            if h > 0 and l > 0 and c > 0:
                ranges.append((h - l) / c)
                closes.append(c)

        if not ranges:
            return 1.0

        avg_range_pct = sum(ranges) / len(ranges)
        # Normalize: 2% average range as baseline
        baseline = 0.02
        factor = avg_range_pct / baseline if baseline > 0 else 1.0
        return max(0.5, min(5.0, factor))  # Clamp to [0.5, 5.0]

    @staticmethod
    def list_supported_symbols() -> list[str]:
        """Return list of symbols with explicit cost profiles."""
        return sorted(_COST_TABLE.keys())

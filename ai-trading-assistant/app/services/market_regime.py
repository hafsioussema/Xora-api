"""
Market regime detection helpers.
"""
from __future__ import annotations

import math


class MarketRegimeDetector:
    """Classify market regime from recent candles."""

    def detect(self, candles: list[dict]) -> dict:
        if not candles or len(candles) < 20:
            return {"status": "insufficient_data"}

        closes: list[float] = []
        volumes: list[float] = []
        for candle in candles:
            close = candle.get("close")
            volume = candle.get("volume", 0.0)
            if isinstance(close, (int, float)):
                closes.append(float(close))
                volumes.append(float(volume) if isinstance(volume, (int, float)) else 0.0)

        if len(closes) < 20:
            return {"status": "insufficient_data"}

        returns: list[float] = []
        for i in range(1, len(closes)):
            prev = closes[i - 1]
            cur = closes[i]
            if prev <= 0:
                continue
            returns.append((cur - prev) / prev)

        if len(returns) < 10:
            return {"status": "insufficient_data"}

        vol_raw = self._stddev(returns[-20:])
        trend_raw = self._trend_strength(closes)
        liq_raw = self._liquidity_score(volumes)

        regime = {
            "volatility": self._volatility_bucket(vol_raw),
            "trend": "trend" if trend_raw >= 0.5 else "range",
            "liquidity": "high" if liq_raw >= 0.5 else "low",
            "scores": {
                "volatility": round(vol_raw, 6),
                "trend": round(trend_raw, 6),
                "liquidity": round(liq_raw, 6),
            },
        }

        return {"status": "detected", "regime": regime}

    @staticmethod
    def _stddev(values: list[float]) -> float:
        if not values:
            return 0.0
        mu = sum(values) / len(values)
        var = sum((v - mu) ** 2 for v in values) / len(values)
        return math.sqrt(max(var, 0.0))

    @staticmethod
    def _trend_strength(closes: list[float]) -> float:
        short = closes[-10:]
        long = closes[-30:] if len(closes) >= 30 else closes
        if not short or not long:
            return 0.0
        short_ma = sum(short) / len(short)
        long_ma = sum(long) / len(long)
        if long_ma == 0:
            return 0.0
        # Normalize absolute MA spread to [0, 1] with a practical cap.
        spread = abs((short_ma - long_ma) / long_ma)
        return min(max(spread / 0.05, 0.0), 1.0)

    @staticmethod
    def _liquidity_score(volumes: list[float]) -> float:
        if len(volumes) < 10:
            return 0.0
        recent = volumes[-5:]
        baseline = volumes[-20:] if len(volumes) >= 20 else volumes
        recent_avg = sum(recent) / len(recent)
        baseline_avg = sum(baseline) / len(baseline)
        if baseline_avg <= 0:
            return 0.0
        ratio = recent_avg / baseline_avg
        # ratio=0.5 -> 0.0, ratio=1.5 -> 1.0
        return min(max((ratio - 0.5), 0.0), 1.0)

    @staticmethod
    def _volatility_bucket(vol_raw: float) -> str:
        if vol_raw < 0.01:
            return "low"
        if vol_raw < 0.03:
            return "medium"
        return "high"

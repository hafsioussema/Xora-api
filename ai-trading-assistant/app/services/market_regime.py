"""
Market regime detection.

Classifies the current market context along three axes:
- volatility: low / medium / high
- trend: trend / range
- liquidity: low / medium / high

The result is designed to be consumed by the prediction consensus layer
so forecasts can be adapted to the current market regime.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import mean, pstdev

from app.services.indicators import compute_atr, compute_adx


@dataclass
class MarketRegimeSnapshot:
    volatility: str
    trend: str
    liquidity: str
    volatility_score: float
    trend_score: float
    liquidity_score: float
    confidence: float


class MarketRegimeDetector:
    """Detects the current market regime from OHLCV candles."""

    def detect(self, candles: list[dict]) -> dict:
        clean = [c for c in candles if c.get("close") is not None]
        if len(clean) < 20:
            return {
                "status": "insufficient_data",
                "message": "Need at least 20 candles to detect regime",
            }

        closes = [float(c["close"]) for c in clean]
        highs = [float(c.get("high", c["close"])) for c in clean]
        lows = [float(c.get("low", c["close"])) for c in clean]
        volumes = [float(c.get("volume", 0.0)) for c in clean]

        volatility = self._classify_volatility(closes, highs, lows)
        trend = self._classify_trend(closes, highs, lows)
        liquidity = self._classify_liquidity(volumes)

        regime = MarketRegimeSnapshot(
            volatility=volatility[0],
            trend=trend[0],
            liquidity=liquidity[0],
            volatility_score=volatility[1],
            trend_score=trend[1],
            liquidity_score=liquidity[1],
            confidence=round(
                max(0.35, min(0.95, 0.45 + (abs(volatility[1]) + abs(trend[1]) + abs(liquidity[1])) / 6.0)),
                4,
            ),
        )

        return {
            "status": "detected",
            "regime": {
                "volatility": regime.volatility,
                "trend": regime.trend,
                "liquidity": regime.liquidity,
                "confidence": regime.confidence,
                "scores": {
                    "volatility": round(regime.volatility_score, 4),
                    "trend": round(regime.trend_score, 4),
                    "liquidity": round(regime.liquidity_score, 4),
                },
            },
        }

    def _classify_volatility(self, closes: list[float], highs: list[float], lows: list[float]) -> tuple[str, float]:
        atr = compute_atr(highs, lows, closes, period=14)
        if atr is None or not closes:
            return "medium", 0.0

        price = closes[-1] or mean(closes)
        if price <= 0:
            return "medium", 0.0

        atr_pct = atr / price
        if len(closes) >= 20 and mean(closes) > 0:
            short_stdev = pstdev(closes[-20:]) / mean(closes[-20:]) if mean(closes[-20:]) else 0.0
        else:
            short_stdev = 0.0

        combined = (atr_pct * 0.65) + (short_stdev * 0.35)
        if combined >= 0.035:
            return "high", min(1.0, combined * 16.0)
        if combined >= 0.018:
            return "medium", min(1.0, combined * 20.0)
        return "low", max(-1.0, 1.0 - combined * 30.0)

    def _classify_trend(self, closes: list[float], highs: list[float], lows: list[float]) -> tuple[str, float]:
        if len(closes) < 20:
            return "range", 0.0

        adx = compute_adx(highs, lows, closes, period=14)
        ema_fast = self._ema(closes, 20)
        ema_slow = self._ema(closes, 50)

        if adx is None or ema_fast is None or ema_slow is None:
            return "range", 0.0

        ema_gap = abs(ema_fast - ema_slow) / max(closes[-1], 1e-9)
        price_slope = 0.0
        if len(closes) >= 15 and closes[-15] != 0:
            price_slope = (closes[-1] - closes[-15]) / closes[-15]

        trend_strength = (adx / 100.0) * 0.65 + min(1.0, abs(price_slope) * 12.0) * 0.2 + min(1.0, ema_gap * 18.0) * 0.15
        if adx >= 24 and ema_gap >= 0.004:
            return "trend", min(1.0, trend_strength)
        if adx >= 20 and abs(price_slope) >= 0.01:
            return "trend", min(1.0, trend_strength)
        return "range", max(-1.0, 1.0 - trend_strength * 2.0)

    def _classify_liquidity(self, volumes: list[float]) -> tuple[str, float]:
        clean = [v for v in volumes if v is not None and v > 0]
        if len(clean) < 10:
            return "medium", 0.0

        recent = mean(clean[-10:])
        baseline = mean(clean[-30:]) if len(clean) >= 30 else mean(clean)
        if baseline <= 0:
            return "medium", 0.0

        ratio = recent / baseline
        if ratio >= 1.2:
            return "high", min(1.0, (ratio - 1.0) * 2.5)
        if ratio <= 0.8:
            return "low", max(-1.0, -((1.0 - ratio) * 2.5))
        return "medium", max(-0.4, min(0.4, (ratio - 1.0) * 2.5))

    @staticmethod
    def _ema(values: list[float], period: int) -> float | None:
        if len(values) < period:
            return None
        alpha = 2.0 / (period + 1.0)
        ema_val = float(values[0])
        for price in values[1:]:
            ema_val = (alpha * float(price)) + ((1 - alpha) * ema_val)
        return ema_val
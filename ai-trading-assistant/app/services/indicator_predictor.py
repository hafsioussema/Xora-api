"""
Technical Indicator Fallback Predictor.
Generates buy/sell/hold signals using RSI, MACD, and Bollinger Bands
when no trained ML models are available.

This provides immediate prediction value without requiring the full
ML training pipeline (data collection → feature engineering → training).
"""
import structlog
from datetime import datetime, timezone
from typing import Optional

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.market_data_repo import MarketDataRepository
from app.services.indicators import (
    compute_rsi,
    compute_macd,
    compute_bollinger,
    compute_volume_features,
)

logger = structlog.get_logger(__name__)


class IndicatorPredictor:
    """
    Pure technical-indicator predictor.
    Uses a weighted vote of RSI, MACD, Bollinger Bands, and volume
    to produce bullish / bearish / neutral signals with confidence.
    """

    # Weights for each indicator in the final vote
    WEIGHTS = {
        "rsi": 0.30,
        "macd": 0.30,
        "bollinger": 0.25,
        "volume": 0.15,
    }

    def __init__(self, db: AsyncIOMotorDatabase):
        self.market_repo = MarketDataRepository(db)

    async def predict(
        self,
        symbol: str = "HBAR/USDT",
        timeframe: str = "1h",
        limit: int = 100,
    ) -> dict:
        """
        Generate a prediction from technical indicators.

        Returns dict matching MLEngineService.predict() format:
        {
            "status": "predicted",
            "prediction": "bullish" | "bearish" | "neutral",
            "confidence": float,
            "probabilities": {...},
            "model_type": "indicators",
            "indicators": {...},
        }
        """
        # Load candles
        candles = await self.market_repo.get_candles(symbol, timeframe, limit=limit)
        if not candles or len(candles) < 40:
            try:
                from app.services.data_collector import DataCollectorService
                collector = DataCollectorService(self.market_repo.db)
                await collector.collect_market_data(symbol=symbol, timeframe=timeframe, limit=max(limit, 200))
                candles = await self.market_repo.get_candles(symbol, timeframe, limit=max(limit, 200))
            except (Exception, ValueError, TypeError, KeyError) as exc:
                logger.warning("   IndicatorPredictor auto-fetch failed for %s (%s): %s", symbol, timeframe, exc)

        if not candles or len(candles) < 40:
            return {
                "status": "insufficient_data",
                "message": f"Need ≥40 candles, got {len(candles) if candles else 0}",
                "symbol": symbol,
            }

        # Sort oldest → newest (repo returns newest first)
        candles.sort(key=lambda c: c.get("timestamp", ""))

        closes = [c["close"] for c in candles if "close" in c]
        volumes = [c["volume"] for c in candles if "volume" in c]

        if len(closes) < 40:
            return {
                "status": "insufficient_data",
                "message": f"Need ≥40 valid close prices, got {len(closes)}",
                "symbol": symbol,
            }

        # ── Compute indicators ──────────────────────────────────
        rsi = compute_rsi(closes)
        macd = compute_macd(closes)
        bollinger = compute_bollinger(closes)
        vol_features = compute_volume_features(volumes) if len(volumes) >= 20 else {}

        # ── Score each indicator ────────────────────────────────
        scores = {}
        reasons = []

        # RSI scoring: < 30 oversold (bullish), > 70 overbought (bearish)
        rsi_score, rsi_reason = self._score_rsi(rsi)
        scores["rsi"] = rsi_score
        if rsi_reason:
            reasons.append(rsi_reason)

        # MACD scoring: histogram positive = bullish, negative = bearish
        macd_score, macd_reason = self._score_macd(macd)
        scores["macd"] = macd_score
        if macd_reason:
            reasons.append(macd_reason)

        # Bollinger scoring: %B < 0.2 = bullish, > 0.8 = bearish
        bb_score, bb_reason = self._score_bollinger(bollinger)
        scores["bollinger"] = bb_score
        if bb_reason:
            reasons.append(bb_reason)

        # Volume scoring: high volume confirms trend
        vol_score, vol_reason = self._score_volume(vol_features)
        scores["volume"] = vol_score
        if vol_reason:
            reasons.append(vol_reason)

        # ── Weighted vote ───────────────────────────────────────
        weighted_sum = sum(
            scores[k] * self.WEIGHTS[k] for k in self.WEIGHTS
        )

        trend_return_12 = 0.0
        if len(closes) >= 13 and closes[-13] != 0:
            trend_return_12 = (closes[-1] - closes[-13]) / closes[-13]

        # Map score to prediction
        if weighted_sum > 0.15:
            prediction = "bullish"
        elif weighted_sum < -0.15:
            prediction = "bearish"
        else:
            if trend_return_12 >= 0.01:
                prediction = "bullish"
                reasons.append(f"Momentum override bullish ({trend_return_12 * 100:.2f}% over 12 bars)")
            elif trend_return_12 <= -0.01:
                prediction = "bearish"
                reasons.append(f"Momentum override bearish ({trend_return_12 * 100:.2f}% over 12 bars)")
            else:
                prediction = "neutral"

        # Confidence: how strongly indicators agree (0.5–0.95 range)
        if prediction == "neutral":
            raw_confidence = min(abs(weighted_sum), 1.0)
            confidence = round(0.45 + raw_confidence * 0.25, 4)
        else:
            strength = max(abs(weighted_sum), min(abs(trend_return_12) * 8, 1.0))
            confidence = round(min(0.92, 0.52 + strength * 0.35), 4)

        # Probabilities
        if prediction == "bullish":
            probabilities = {
                "bullish": confidence,
                "neutral": round((1 - confidence) * 0.6, 4),
                "bearish": round((1 - confidence) * 0.4, 4),
            }
        elif prediction == "bearish":
            probabilities = {
                "bearish": confidence,
                "neutral": round((1 - confidence) * 0.6, 4),
                "bullish": round((1 - confidence) * 0.4, 4),
            }
        else:
            probabilities = {
                "neutral": confidence,
                "bullish": round((1 - confidence) * 0.5, 4),
                "bearish": round((1 - confidence) * 0.5, 4),
            }

        logger.info(
            " Indicator prediction: %s (conf=%.0f%%) — %s",
            prediction, confidence * 100, ", ".join(reasons) or "mixed signals",
        )

        result = {
            "status": "predicted",
            "symbol": symbol,
            "timeframe": timeframe,
            "prediction": prediction,
            "confidence": confidence,
            "probabilities": probabilities,
            "model_type": "indicators",
            "model_version": "indicator_v1",
            "indicators": {
                "rsi": rsi,
                "macd_line": macd.get("macd_line"),
                "macd_signal": macd.get("macd_signal"),
                "macd_histogram": macd.get("macd_histogram"),
                "bb_percent_b": bollinger.get("bb_percent_b"),
                "bb_width": bollinger.get("bb_width"),
                "volume_ratio": vol_features.get("volume_ratio"),
            },
            "reasons": reasons,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }

        # Store indicator prediction for backtesting/tracking
        try:
            from app.repositories.predictions_repo import PredictionsRepository
            prediction_doc = {
                "timestamp": datetime.now(timezone.utc),
                "symbol": symbol,
                "timeframe": timeframe,
                "prediction": prediction,
                "confidence": confidence,
                "probabilities": probabilities,
                "model_version": "indicator_v1",
                "model_type": "indicators",
                "features_snapshot": result["indicators"],
                "reasons": reasons,
                "created_at": datetime.now(timezone.utc),
            }
            pred_repo = PredictionsRepository(self.market_repo.db)
            await pred_repo.save_prediction(prediction_doc)
        except (Exception, ValueError, TypeError, KeyError) as exc:
            logger.error("Failed to save indicator prediction for tracking: %s", exc)

        return result

    # ── Indicator Scoring ───────────────────────────────────────

    @staticmethod
    def _score_rsi(rsi: Optional[float]) -> tuple[float, str]:
        """Score: -1 (bearish) to +1 (bullish)."""
        if rsi is None:
            return 0.0, ""
        if rsi < 25:
            return 1.0, f"RSI strongly oversold ({rsi:.1f})"
        if rsi < 30:
            return 0.7, f"RSI oversold ({rsi:.1f})"
        if rsi < 40:
            return 0.3, f"RSI leaning oversold ({rsi:.1f})"
        if rsi > 75:
            return -1.0, f"RSI strongly overbought ({rsi:.1f})"
        if rsi > 70:
            return -0.7, f"RSI overbought ({rsi:.1f})"
        if rsi > 60:
            return -0.3, f"RSI leaning overbought ({rsi:.1f})"
        return 0.0, ""

    @staticmethod
    def _score_macd(macd: dict) -> tuple[float, str]:
        """Score based on MACD histogram direction and magnitude."""
        histogram = macd.get("macd_histogram")
        macd_line = macd.get("macd_line")
        signal = macd.get("macd_signal")

        if histogram is None:
            return 0.0, ""

        # Strong signal when histogram is large relative to signal
        if signal and signal != 0:
            magnitude = abs(histogram / signal) if abs(signal) > 1e-10 else abs(histogram) * 1000
        else:
            magnitude = abs(histogram) * 10000  # Scale for small values

        if histogram > 0:
            score = min(magnitude * 0.5, 1.0)
            if score > 0.3:
                return score, "MACD bullish momentum"
            return score, ""
        else:
            score = -min(magnitude * 0.5, 1.0)
            if score < -0.3:
                return score, "MACD bearish momentum"
            return score, ""

    @staticmethod
    def _score_bollinger(bb: dict) -> tuple[float, str]:
        """Score based on Bollinger %B position."""
        pct_b = bb.get("bb_percent_b")
        if pct_b is None:
            return 0.0, ""

        if pct_b < 0.1:
            return 0.9, f"Price below lower Bollinger Band (%B={pct_b:.2f})"
        if pct_b < 0.2:
            return 0.5, f"Price near lower band (%B={pct_b:.2f})"
        if pct_b > 0.9:
            return -0.9, f"Price above upper Bollinger Band (%B={pct_b:.2f})"
        if pct_b > 0.8:
            return -0.5, f"Price near upper band (%B={pct_b:.2f})"
        return 0.0, ""

    @staticmethod
    def _score_volume(vol: dict) -> tuple[float, str]:
        """Volume confirms trend but doesn't set direction."""
        ratio = vol.get("volume_ratio")
        if ratio is None:
            return 0.0, ""

        if ratio > 2.0:
            return 0.0, "High volume spike (confirms trend)"  # Neutral score, just amplifies
        if ratio > 1.5:
            return 0.0, "Above-average volume"
        if ratio < 0.5:
            return 0.0, "Low volume (weak conviction)"
        return 0.0, ""

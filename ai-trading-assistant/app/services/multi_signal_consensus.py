"""
Multi-signal consensus service.
Combines ML and technical outputs into a single directional signal.
"""
from __future__ import annotations

from motor.motor_asyncio import AsyncIOMotorDatabase


class MultiSignalConsensusService:
    """Build a lightweight consensus from available model outputs."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db

    async def build_consensus(
        self,
        *,
        symbol: str,
        timeframe: str,
        ml_result: dict | None = None,
        technical_result: dict | None = None,
        sentiment_score: float | None = None,
    ) -> dict:
        signals = []
        for result in (ml_result or {}, technical_result or {}):
            status = result.get("status")
            prediction = result.get("prediction")
            confidence = result.get("confidence")
            if status == "predicted" and prediction:
                try:
                    confidence_value = float(confidence or 0.0)
                except (TypeError, ValueError):
                    confidence_value = 0.0
                signals.append((str(prediction).lower(), confidence_value))

        if not signals:
            return {
                "status": "no_signal",
                "symbol": symbol,
                "timeframe": timeframe,
                "consensus": {"signals_used": 0},
            }

        weights = {"bullish": 0.0, "bearish": 0.0, "neutral": 0.0}
        for direction, confidence in signals:
            if direction in weights:
                weights[direction] += max(0.0, min(1.0, confidence))
            else:
                weights["neutral"] += max(0.0, min(1.0, confidence))

        sentiment_payload = {
            "score": None,
            "bias": "neutral",
            "weight_boost": 0.0,
        }
        reasons: list[str] = []

        try:
            if sentiment_score is not None:
                sentiment_value = float(sentiment_score)
                sentiment_payload["score"] = round(sentiment_value, 4)
                if sentiment_value >= 0.2:
                    sentiment_payload["bias"] = "bullish"
                elif sentiment_value <= -0.2:
                    sentiment_payload["bias"] = "bearish"

                boost = min(0.2, abs(sentiment_value) * 0.2)
                sentiment_payload["weight_boost"] = round(boost, 4)
                if sentiment_payload["bias"] in {"bullish", "bearish"} and boost > 0:
                    weights[sentiment_payload["bias"]] += boost
                    reasons.append(
                        f"Sentiment tilt {sentiment_payload['bias']} (score={sentiment_value:.2f})"
                    )
        except (TypeError, ValueError):
            sentiment_payload = {
                "score": None,
                "bias": "neutral",
                "weight_boost": 0.0,
            }

        prediction = max(weights.items(), key=lambda item: item[1])[0]
        total = sum(weights.values()) or 1.0
        confidence = weights[prediction] / total

        return {
            "status": "predicted",
            "symbol": symbol,
            "timeframe": timeframe,
            "prediction": prediction,
            "confidence": round(confidence, 4),
            "sentiment": sentiment_payload,
            "reasons": reasons,
            "consensus": {
                "signals_used": len(signals),
                "weights": weights,
            },
        }

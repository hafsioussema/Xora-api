"""
Multi-signal consensus prediction service.

Combines:
- ML prediction
- Technical indicator prediction
- Trend detection (EMA + structure)
- Volume/momentum signal

Output is a consensus prediction used as final signal for decisioning.
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import pstdev
from typing import Any

from motor.motor_asyncio import AsyncIOMotorDatabase

from app.repositories.market_data_repo import MarketDataRepository
from app.services.backtest_costs import CostModel
from app.services.indicators import compute_macd, compute_roc, compute_volume_features
from app.services.market_regime import MarketRegimeDetector


@dataclass
class SignalVote:
    name: str
    prediction: str
    confidence: float
    weight: float
    reason: str


class MultiSignalConsensusService:
    """Builds a weighted consensus across multiple signal families."""

    WEIGHTS = {
        "ml": 0.45,
        "technical": 0.25,
        "trend": 0.20,
        "volume_momentum": 0.10,
    }

    def __init__(self, db: AsyncIOMotorDatabase):
        self.market_repo = MarketDataRepository(db)
        self.regime_detector = MarketRegimeDetector()
        self.cost_model = CostModel()

    async def build_consensus(
        self,
        *,
        symbol: str,
        timeframe: str,
        ml_result: dict | None,
        technical_result: dict | None,
    ) -> dict:
        candles = await self.market_repo.get_candles(symbol, timeframe, limit=160)
        candles = list(reversed(candles or []))

        closes = [float(c["close"]) for c in candles if c.get("close") is not None]
        highs = [float(c.get("high", c.get("close", 0.0))) for c in candles if c.get("close") is not None]
        lows = [float(c.get("low", c.get("close", 0.0))) for c in candles if c.get("close") is not None]
        volumes = [float(c.get("volume", 0.0)) for c in candles if c.get("close") is not None]

        regime_result = self.regime_detector.detect(candles)
        regime = regime_result.get("regime") if regime_result.get("status") == "detected" else None
        adjusted_weights = self._adjust_weights_for_regime(self.WEIGHTS, regime)

        votes: list[SignalVote] = []

        ml_vote = self._vote_from_ml(ml_result, adjusted_weights)
        if ml_vote:
            votes.append(ml_vote)

        technical_vote = self._vote_from_technical(technical_result, adjusted_weights)
        if technical_vote:
            votes.append(technical_vote)

        trend_vote = self._vote_from_trend(closes, highs, lows, adjusted_weights)
        if trend_vote:
            votes.append(trend_vote)

        volume_momentum_vote = self._vote_from_volume_momentum(closes, volumes, adjusted_weights)
        if volume_momentum_vote:
            votes.append(volume_momentum_vote)

        if not votes:
            return {
                "status": "insufficient_data",
                "message": "No available signals for consensus",
                "symbol": symbol,
                "timeframe": timeframe,
            }

        meta_signal = self._build_meta_signal(
            ml_result=ml_result,
            technical_result=technical_result,
            trend_vote=trend_vote,
        )

        weighted_score = 0.0
        weight_sum = 0.0
        for vote in votes:
            direction_score = self._direction_to_score(vote.prediction)
            weighted_score += direction_score * vote.confidence * vote.weight
            weight_sum += vote.weight

        normalized_score = weighted_score / weight_sum if weight_sum > 0 else 0.0
        prediction = self._score_to_prediction(normalized_score)
        probabilities = self._score_to_probabilities(normalized_score)
        agreement = self._compute_agreement(votes, prediction)
        neutral_votes = sum(1 for vote in votes if vote.prediction == "neutral")
        neutral_ratio = (neutral_votes / len(votes)) if votes else 0.0
        uncertainty = self._build_uncertainty_profile(
            votes=votes,
            prediction=prediction,
            agreement=agreement,
            ml_result=ml_result,
            technical_result=technical_result,
            probabilities=probabilities,
            regime=regime,
        )

        # Confidence combines consensus strength and inter-signal agreement.
        peak_prob = max(probabilities.values())
        confidence = min(0.99, max(0.0, peak_prob * 0.75 + agreement * 0.25))
        confidence = self._apply_regime_confidence_adjustment(confidence, regime)
        confidence = self._apply_uncertainty_confidence_adjustment(confidence, uncertainty)
        if neutral_votes >= 3:
            confidence = max(0.0, confidence * 0.85)
            normalized_score *= 0.85
        probabilities = self._rebalance_probabilities(probabilities, confidence, prediction)
        signal_strength = abs(normalized_score)
        execution_costs = self._estimate_execution_costs(
            symbol=symbol,
            timeframe=timeframe,
            candles=candles,
            signal_strength=signal_strength,
            confidence=confidence,
            prediction=prediction,
        )
        cost_pressure = float(execution_costs.get("cost_pressure", 0.0) or 0.0)
        net_edge_bps = float(execution_costs.get("net_edge_bps", 0.0) or 0.0)

        # Cost-aware dampening: expensive execution should lower effective confidence.
        if prediction != "neutral" and cost_pressure > 0.0:
            confidence = max(0.0, min(0.99, confidence * (1.0 - min(0.35, 0.35 * cost_pressure))))
            probabilities = self._rebalance_probabilities(probabilities, confidence, prediction)
        if prediction != "neutral" and net_edge_bps < 0.0:
            normalized_score *= 0.85
            signal_strength = abs(normalized_score)

        if prediction == "neutral" or confidence < 0.55:
            uncertainty["should_abstain"] = True
            uncertainty["should_trust"] = False
        else:
            uncertainty["should_abstain"] = bool(uncertainty.get("should_abstain", False))

        if prediction != "neutral" and net_edge_bps < 0.0:
            uncertainty["should_abstain"] = True
            uncertainty["should_trust"] = False
            uncertainty.setdefault("notes", []).append(
                f"Execution costs exceed estimated gross edge (net_edge_bps={net_edge_bps:.2f})"
            )

        if neutral_votes >= 3:
            uncertainty.setdefault("notes", []).append(
                f"Neutral-dominant vote mix detected ({neutral_votes}/{len(votes)} neutral); confidence dampened"
            )

        return {
            "status": "predicted",
            "symbol": symbol,
            "timeframe": timeframe,
            "prediction": prediction,
            "confidence": round(confidence, 4),
            "confidence_raw": round(peak_prob, 4),
            "probabilities": probabilities,
            "class_confidence": probabilities,
            "model_type": "multi_signal_consensus",
            "model_version": "consensus_v1",
            "source": "multi_signal_consensus",
            "meta_signal": meta_signal,
            "consensus": {
                "score": round(normalized_score, 4),
                "signal_strength": round(signal_strength, 4),
                "agreement": round(agreement, 4),
                "neutral_votes": neutral_votes,
                "neutral_ratio": round(neutral_ratio, 4),
                "signals_used": len(votes),
                "weights": adjusted_weights,
                "votes": [
                    {
                        "name": v.name,
                        "prediction": v.prediction,
                        "confidence": round(v.confidence, 4),
                        "weight": round(v.weight, 4),
                        "reason": v.reason,
                    }
                    for v in votes
                ],
            },
            "uncertainty": uncertainty,
            "execution_costs": execution_costs,
            "market_regime": regime or {
                "volatility": "medium",
                "trend": "range",
                "liquidity": "medium",
                "confidence": 0.0,
            },
            "reasons": [f"{v.name}: {v.reason}" for v in votes if v.reason],
            "indicators": (technical_result or {}).get("indicators", {}),
            "ml_prediction": (ml_result or {}).get("prediction"),
            "ml_confidence": (ml_result or {}).get("confidence"),
        }

    def _vote_from_ml(self, ml_result: dict | None, weights: dict[str, float]) -> SignalVote | None:
        if not ml_result or ml_result.get("status") != "predicted":
            return None
        prediction = str(ml_result.get("prediction") or "neutral")
        confidence = float(ml_result.get("confidence", 0.0) or 0.0)
        return SignalVote(
            name="ml",
            prediction=prediction,
            confidence=max(0.0, min(0.999, confidence)),
            weight=weights["ml"],
            reason=f"ML predicts {prediction} with {confidence:.0%}",
        )

    def _vote_from_technical(self, technical_result: dict | None, weights: dict[str, float]) -> SignalVote | None:
        if not technical_result or technical_result.get("status") != "predicted":
            return None
        prediction = str(technical_result.get("prediction") or "neutral")
        confidence = float(technical_result.get("confidence", 0.0) or 0.0)
        return SignalVote(
            name="technical",
            prediction=prediction,
            confidence=max(0.0, min(0.999, confidence)),
            weight=weights["technical"],
            reason=f"Technical stack signals {prediction} ({confidence:.0%})",
        )

    def _vote_from_trend(self, closes: list[float], highs: list[float], lows: list[float], weights: dict[str, float]) -> SignalVote | None:
        if len(closes) < 60 or len(highs) < 60 or len(lows) < 60:
            return None

        ema_fast = self._ema(closes, 20)
        ema_slow = self._ema(closes, 50)
        if ema_fast is None or ema_slow is None:
            return None

        recent_high = max(highs[-20:])
        prior_high = max(highs[-40:-20])
        recent_low = min(lows[-20:])
        prior_low = min(lows[-40:-20])
        structure_score = 0.0
        if recent_high > prior_high and recent_low > prior_low:
            structure_score = 1.0
        elif recent_high < prior_high and recent_low < prior_low:
            structure_score = -1.0

        ema_score = 1.0 if ema_fast > ema_slow else -1.0 if ema_fast < ema_slow else 0.0
        trend_return = 0.0
        if closes[-40] != 0:
            trend_return = (closes[-1] - closes[-40]) / closes[-40]
        momentum_score = max(-1.0, min(1.0, trend_return * 8.0))

        total_score = 0.5 * ema_score + 0.3 * structure_score + 0.2 * momentum_score
        prediction = self._score_to_prediction(total_score, bullish_threshold=0.1, bearish_threshold=-0.1)
        confidence = min(0.95, 0.45 + abs(total_score) * 0.35)

        return SignalVote(
            name="trend",
            prediction=prediction,
            confidence=max(0.0, min(0.999, confidence)),
            weight=weights["trend"],
            reason=f"EMA20/50 and structure imply {prediction}",
        )

    def _vote_from_volume_momentum(self, closes: list[float], volumes: list[float], weights: dict[str, float]) -> SignalVote | None:
        if len(closes) < 30 or len(volumes) < 30:
            return None

        roc = compute_roc(closes, period=12)
        macd = compute_macd(closes)
        vol = compute_volume_features(volumes, sma_period=20)

        roc_score = 0.0 if roc is None else max(-1.0, min(1.0, float(roc) / 6.0))
        macd_hist = macd.get("macd_histogram")
        macd_score = 0.0 if macd_hist is None else max(-1.0, min(1.0, float(macd_hist) * 1200.0))

        vol_ratio = vol.get("volume_ratio")
        vol_amp = 1.0
        if vol_ratio is not None:
            vol_amp = max(0.7, min(1.35, float(vol_ratio)))

        signal_score = (0.55 * roc_score + 0.45 * macd_score) * vol_amp
        prediction = self._score_to_prediction(signal_score, bullish_threshold=0.12, bearish_threshold=-0.12)
        confidence = min(0.9, 0.42 + abs(signal_score) * 0.38)

        return SignalVote(
            name="volume_momentum",
            prediction=prediction,
            confidence=max(0.0, min(0.999, confidence)),
            weight=weights["volume_momentum"],
            reason=f"ROC/MACD with volume amplification suggests {prediction}",
        )

    def _build_meta_signal(
        self,
        *,
        ml_result: dict | None,
        technical_result: dict | None,
        trend_vote: SignalVote | None,
    ) -> dict[str, Any]:
        ml_prediction = str((ml_result or {}).get("prediction") or "neutral")
        ml_confidence = float((ml_result or {}).get("confidence", 0.0) or 0.0)
        technical_prediction = str((technical_result or {}).get("prediction") or "neutral")
        technical_confidence = float((technical_result or {}).get("confidence", 0.0) or 0.0)
        trend_prediction = str((trend_vote.prediction if trend_vote else "neutral") or "neutral")
        trend_confidence = float((trend_vote.confidence if trend_vote else 0.0) or 0.0)

        ml_score = self._direction_to_score(ml_prediction)
        technical_score = self._direction_to_score(technical_prediction)
        trend_score = self._direction_to_score(trend_prediction)

        final_signal_score = (
            0.50 * ml_score
            + 0.30 * technical_score
            + 0.20 * trend_score
        )

        confidence = min(
            0.99,
            max(
                0.0,
                (abs(final_signal_score) * 0.65)
                + ((ml_confidence + technical_confidence + trend_confidence) / 3.0) * 0.35,
            ),
        )

        if final_signal_score >= 0.15:
            direction = "bullish"
        elif final_signal_score <= -0.15:
            direction = "bearish"
        else:
            direction = "neutral"

        return {
            "score": round(final_signal_score, 4),
            "direction": direction,
            "confidence": round(confidence, 4),
            "components": {
                "ml": {
                    "prediction": ml_prediction,
                    "score": round(ml_score, 4),
                    "weight": 0.50,
                    "confidence": round(ml_confidence, 4),
                },
                "indicators": {
                    "prediction": technical_prediction,
                    "score": round(technical_score, 4),
                    "weight": 0.30,
                    "confidence": round(technical_confidence, 4),
                },
                "trend": {
                    "prediction": trend_prediction,
                    "score": round(trend_score, 4),
                    "weight": 0.20,
                    "confidence": round(trend_confidence, 4),
                },
            },
            "weights": {
                "ml": 0.50,
                "indicators": 0.30,
                "trend": 0.20,
            },
        }

    def _adjust_weights_for_regime(self, base_weights: dict[str, float], regime: dict | None) -> dict[str, float]:
        adjusted = dict(base_weights)
        if not regime:
            return adjusted

        trend = str(regime.get("trend") or "range")
        volatility = str(regime.get("volatility") or "medium")
        liquidity = str(regime.get("liquidity") or "medium")

        if trend == "trend":
            adjusted["ml"] *= 1.08
            adjusted["trend"] *= 1.20
            adjusted["technical"] *= 0.92
        else:
            adjusted["technical"] *= 1.12
            adjusted["volume_momentum"] *= 1.08

        if volatility == "high":
            adjusted["ml"] *= 0.92
            adjusted["technical"] *= 0.94
            adjusted["trend"] *= 0.90
        elif volatility == "low":
            adjusted["technical"] *= 1.05

        if liquidity == "low":
            adjusted["ml"] *= 0.90
            adjusted["technical"] *= 0.92
            adjusted["volume_momentum"] *= 0.88
        elif liquidity == "high":
            adjusted["volume_momentum"] *= 1.08

        total = sum(adjusted.values()) or 1.0
        return {key: round(value / total, 4) for key, value in adjusted.items()}

    def _apply_regime_confidence_adjustment(self, confidence: float, regime: dict | None) -> float:
        if not regime:
            return confidence

        volatility = str(regime.get("volatility") or "medium")
        trend = str(regime.get("trend") or "range")
        liquidity = str(regime.get("liquidity") or "medium")

        factor = 1.0
        if volatility == "high":
            factor *= 0.9
        elif volatility == "low":
            factor *= 1.03

        if trend == "trend":
            factor *= 1.04
        else:
            factor *= 0.98

        if liquidity == "low":
            factor *= 0.88
        elif liquidity == "high":
            factor *= 1.03

        return max(0.0, min(0.99, confidence * factor))

    def _rebalance_probabilities(self, probabilities: dict[str, float], confidence: float, prediction: str) -> dict[str, float]:
        if not probabilities:
            return probabilities

        adjusted = dict(probabilities)
        peak_key = prediction if prediction in adjusted else max(adjusted, key=adjusted.get)
        remainder = max(0.0, 1.0 - confidence)
        adjusted[peak_key] = round(confidence, 4)

        other_keys = [key for key in adjusted if key != peak_key]
        if other_keys:
            spread = remainder / len(other_keys)
            for key in other_keys:
                adjusted[key] = round(spread, 4)

        total = sum(adjusted.values()) or 1.0
        return {key: round(value / total, 4) for key, value in adjusted.items()}

    def _estimate_execution_costs(
        self,
        *,
        symbol: str,
        timeframe: str,
        candles: list[dict],
        signal_strength: float,
        confidence: float,
        prediction: str,
    ) -> dict[str, float | int | str | bool]:
        vol_factor = self.cost_model.estimate_volatility_factor(candles)
        costs = self.cost_model.get_costs(symbol=symbol, timeframe=timeframe, volatility_factor=vol_factor)
        total_cost_bps = float(costs.get("total_cost_bps", 0.0) or 0.0)

        expected_move_bps = self._expected_move_bps(candles)
        gross_edge_bps = expected_move_bps * max(0.0, signal_strength) * max(0.0, confidence)
        net_edge_bps = gross_edge_bps - total_cost_bps
        cost_pressure = min(1.0, total_cost_bps / max(gross_edge_bps, 1.0))
        trade_viable = prediction != "neutral" and net_edge_bps > 0.0

        return {
            **costs,
            "volatility_factor": round(vol_factor, 4),
            "expected_move_bps": round(expected_move_bps, 2),
            "gross_edge_bps": round(gross_edge_bps, 2),
            "net_edge_bps": round(net_edge_bps, 2),
            "cost_pressure": round(cost_pressure, 4),
            "trade_viable_after_costs": trade_viable,
        }

    @staticmethod
    def _expected_move_bps(candles: list[dict]) -> float:
        if not candles or len(candles) < 12:
            return 35.0

        window = candles[-20:]
        moves: list[float] = []
        for bar in window:
            try:
                high = float(bar.get("high", 0.0) or 0.0)
                low = float(bar.get("low", 0.0) or 0.0)
                close = float(bar.get("close", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            if close <= 0.0:
                continue
            moves.append(((high - low) / close) * 10000.0)

        if not moves:
            return 35.0

        return max(10.0, min(400.0, sum(moves) / len(moves)))

    @staticmethod
    def _direction_to_score(direction: str) -> float:
        d = direction.lower()
        if d == "bullish" or d == "long":
            return 1.0
        if d == "bearish" or d == "short":
            return -1.0
        return 0.0

    def _score_to_prediction(
        self,
        score: float,
        bullish_threshold: float = 0.15,
        bearish_threshold: float = -0.15,
    ) -> str:
        if score >= bullish_threshold:
            return "bullish"
        if score <= bearish_threshold:
            return "bearish"
        return "neutral"

    def _score_to_probabilities(self, score: float) -> dict[str, float]:
        s = max(-1.0, min(1.0, score))
        bullish = max(0.02, min(0.96, 0.33 + 0.42 * s))
        bearish = max(0.02, min(0.96, 0.33 - 0.42 * s))
        neutral = max(0.02, 1.0 - bullish - bearish)

        total = bullish + bearish + neutral
        probs = {
            "bullish": round(bullish / total, 4),
            "neutral": round(neutral / total, 4),
            "bearish": round(bearish / total, 4),
        }
        return probs

    def _compute_agreement(self, votes: list[SignalVote], final_prediction: str) -> float:
        weight_total = sum(v.weight for v in votes) or 1.0
        matched = 0.0
        for vote in votes:
            if vote.prediction == final_prediction:
                matched += vote.weight
            elif final_prediction == "neutral" and vote.prediction == "neutral":
                matched += vote.weight
        return max(0.0, min(1.0, matched / weight_total))

    def _build_uncertainty_profile(
        self,
        *,
        votes: list[SignalVote],
        prediction: str,
        agreement: float,
        ml_result: dict | None,
        technical_result: dict | None,
        probabilities: dict[str, float],
        regime: dict | None,
    ) -> dict[str, Any]:
        model_confidences = self._extract_model_confidences(ml_result)
        model_variance = self._normalized_std(model_confidences)

        signal_disagreement = self._compute_signal_disagreement(votes, prediction)
        class_spread = self._normalized_std(list(probabilities.values()))
        regime_penalty = self._regime_uncertainty_penalty(regime)

        base_uncertainty = (
            0.35 * model_variance
            + 0.35 * signal_disagreement
            + 0.20 * class_spread
            + 0.10 * regime_penalty
        )
        # Low agreement should increase uncertainty even when model variance is small.
        base_uncertainty = min(1.0, max(base_uncertainty, 1.0 - agreement))

        level = self._uncertainty_level(base_uncertainty)
        should_trust = base_uncertainty < 0.55 and agreement >= 0.5 and model_variance < 0.35

        return {
            "score": round(base_uncertainty, 4),
            "level": level,
            "should_trust": should_trust,
            "should_abstain": not should_trust,
            "confidence_gap": round(max(0.0, 1.0 - base_uncertainty), 4),
            "components": {
                "model_variance": round(model_variance, 4),
                "signal_disagreement": round(signal_disagreement, 4),
                "class_spread": round(class_spread, 4),
                "regime_penalty": round(regime_penalty, 4),
                "agreement_shortfall": round(max(0.0, 1.0 - agreement), 4),
            },
            "notes": self._uncertainty_notes(
                prediction=prediction,
                base_uncertainty=base_uncertainty,
                agreement=agreement,
                model_variance=model_variance,
                signal_disagreement=signal_disagreement,
                technical_result=technical_result,
            ),
        }

    @staticmethod
    def _extract_model_confidences(ml_result: dict | None) -> list[float]:
        if not ml_result:
            return []

        votes = ml_result.get("model_votes") or []
        confidences: list[float] = []
        for vote in votes:
            try:
                confidence = float(vote.get("confidence", 0.0) or 0.0)
            except (TypeError, ValueError):
                continue
            confidences.append(max(0.0, min(0.999, confidence)))

        if confidences:
            return confidences

        direct_confidence = ml_result.get("confidence")
        if direct_confidence is not None:
            try:
                return [max(0.0, min(0.999, float(direct_confidence)))]
            except (TypeError, ValueError):
                return []

        return []

    @staticmethod
    def _normalized_std(values: list[float]) -> float:
        clean = [max(0.0, min(1.0, float(value))) for value in values if value is not None]
        if len(clean) < 2:
            return 0.0
        return max(0.0, min(1.0, pstdev(clean) / 0.5))

    def _compute_signal_disagreement(self, votes: list[SignalVote], prediction: str) -> float:
        if not votes:
            return 1.0

        total_weight = sum(v.weight for v in votes) or 1.0
        opposing_weight = 0.0
        neutral_weight = 0.0

        for vote in votes:
            if vote.prediction == prediction:
                continue
            if vote.prediction == "neutral":
                neutral_weight += vote.weight
            else:
                opposing_weight += vote.weight

        disagreement = (opposing_weight * 0.75 + neutral_weight * 0.35) / total_weight
        return max(0.0, min(1.0, disagreement))

    @staticmethod
    def _regime_uncertainty_penalty(regime: dict | None) -> float:
        if not regime:
            return 0.2

        volatility = str(regime.get("volatility") or "medium")
        trend = str(regime.get("trend") or "range")
        liquidity = str(regime.get("liquidity") or "medium")

        penalty = 0.0
        if volatility == "high":
            penalty += 0.18
        elif volatility == "low":
            penalty += 0.04

        if trend == "range":
            penalty += 0.08
        else:
            penalty += 0.02

        if liquidity == "low":
            penalty += 0.18
        elif liquidity == "medium":
            penalty += 0.06

        return max(0.0, min(1.0, penalty))

    @staticmethod
    def _uncertainty_level(score: float) -> str:
        if score >= 0.75:
            return "high"
        if score >= 0.45:
            return "medium"
        return "low"

    @staticmethod
    def _uncertainty_notes(
        *,
        prediction: str,
        base_uncertainty: float,
        agreement: float,
        model_variance: float,
        signal_disagreement: float,
        technical_result: dict | None,
    ) -> list[str]:
        notes: list[str] = []
        if base_uncertainty >= 0.75:
            notes.append("High uncertainty: abstention recommended")
        if agreement < 0.5:
            notes.append("Low signal agreement")
        if model_variance >= 0.35:
            notes.append("Model dispersion is elevated")
        if signal_disagreement >= 0.35:
            notes.append("Signals are materially split")
        if prediction == "neutral":
            notes.append("Neutral output usually indicates weaker edge")
        if technical_result and technical_result.get("status") != "predicted":
            notes.append("Technical fallback unavailable")
        return notes

    def _apply_uncertainty_confidence_adjustment(self, confidence: float, uncertainty: dict[str, Any]) -> float:
        score = float(uncertainty.get("score", 0.0) or 0.0)
        if score <= 0:
            return confidence

        adjusted = confidence * (1.0 - min(0.45, score * 0.35))
        if uncertainty.get("should_abstain"):
            adjusted *= 0.92
        return max(0.0, min(0.99, adjusted))

    @staticmethod
    def _ema(values: list[float], period: int) -> float | None:
        if len(values) < period:
            return None
        alpha = 2.0 / (period + 1.0)
        ema_val = float(values[0])
        for price in values[1:]:
            ema_val = (alpha * float(price)) + ((1 - alpha) * ema_val)
        return ema_val

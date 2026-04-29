import structlog
import uuid
import math
from datetime import datetime, timezone

from app.models.decisions import DecisionRecommendRequest, DecisionRecommendation, DecisionRiskGate, DecisionHistoryDocument
from app.config import settings

logger = structlog.get_logger(__name__)


class DecisionRecommendationMixin:
    """Handles generating trading recommendations by blending ML and rule-based risk systems."""

    async def _resolve_server_portfolio_context(self, user_id: str, symbol: str) -> dict | None:
        if not settings.decision_recommend_use_server_portfolio_context:
            return None

        portfolio = await self.db["sandbox_portfolios"].find_one(
            {"user_id": user_id},
            {"_id": 0, "usdt_balance": 1, "positions": 1, "total_value": 1},
        )
        if not portfolio:
            return None

        def _num(value: object) -> float:
            try:
                return float(value or 0.0)
            except Exception as _exc:
                logger.debug("Silenced exception", exc_info=True)
                return 0.0

        positions = portfolio.get("positions") or {}
        usdt_balance = _num(portfolio.get("usdt_balance"))
        total_value = _num(portfolio.get("total_value"))
        if total_value <= 0:
            positions_value = 0.0
            for position in positions.values():
                pos = position or {}
                current_value = _num(pos.get("current_value"))
                if current_value <= 0:
                    current_value = _num(pos.get("amount")) * _num(pos.get("avg_price"))
                positions_value += max(0.0, current_value)
            total_value = usdt_balance + positions_value

        if total_value <= 0:
            return None

        base_asset = symbol.split("/")[0].upper() if "/" in symbol else symbol.upper()
        position = positions.get(base_asset) or {}
        position_value = _num(position.get("current_value"))
        if position_value <= 0:
            position_value = _num(position.get("amount")) * _num(position.get("avg_price"))

        current_exposure_pct = (position_value / total_value) * 100.0 if total_value > 0 else 0.0
        return {
            "portfolio_value": float(total_value),
            "peak_portfolio_value": float(total_value),
            "current_portfolio_value": float(total_value),
            "current_exposure_pct": max(0.0, min(100.0, float(current_exposure_pct))),
        }

    def _extract_candle_ohlc(self, candle: dict | None) -> tuple[float | None, float | None, float | None]:
        if not isinstance(candle, dict):
            return None, None, None
        high = self._safe_float(candle.get("high"))
        low = self._safe_float(candle.get("low"))
        close = self._safe_float(candle.get("close"))
        if close is None:
            close = self._safe_float(candle.get("last")) or self._safe_float(candle.get("price"))
        return high, low, close

    @staticmethod
    def _extract_close(candle: dict | None) -> float | None:
        if not isinstance(candle, dict):
            return None
        for key in ("close", "last", "price"):
            value = candle.get(key)
            try:
                if value is None:
                    continue
                return float(value)
            except Exception as _exc:
                logger.debug("Silenced exception", exc_info=True)
                continue
        return None

    @staticmethod
    def _pearson_corr(x: list[float], y: list[float]) -> float | None:
        if len(x) < 3 or len(x) != len(y):
            return None
        n = len(x)
        mean_x = sum(x) / n
        mean_y = sum(y) / n
        num = sum((a - mean_x) * (b - mean_y) for a, b in zip(x, y))
        den_x = math.sqrt(sum((a - mean_x) ** 2 for a in x))
        den_y = math.sqrt(sum((b - mean_y) ** 2 for b in y))
        den = den_x * den_y
        if den <= 0:
            return None
        corr = num / den
        return max(-1.0, min(1.0, float(corr)))

    async def _get_correlation_overlay(self, symbol: str, timeframe: str) -> dict:
        ref_assets = [
            asset.strip().upper()
            for asset in str(settings.decision_correlation_reference_assets or "").split(",")
            if asset.strip()
        ]
        ref_assets = [asset for asset in ref_assets if asset != symbol.upper()]
        if not ref_assets:
            return {"count": 0, "avg_abs_corr": 0.0, "max_abs_corr": 0.0, "items": []}

        lookback = max(20, int(settings.decision_correlation_lookback_candles))
        try:
            base_rows = await self.market_repo.get_candles(symbol=symbol, timeframe=timeframe, limit=lookback)
        except Exception:
            logger.debug("decision_correlation_overlay_market_data_unavailable", exc_info=True)
            return {"count": 0, "avg_abs_corr": 0.0, "max_abs_corr": 0.0, "items": []}
        base_close = [self._extract_close(row) for row in reversed(base_rows)]
        base_values = [float(v) for v in base_close if isinstance(v, (int, float))]
        if len(base_values) < 20:
            return {"count": 0, "avg_abs_corr": 0.0, "max_abs_corr": 0.0, "items": []}

        items: list[dict] = []
        for ref_symbol in ref_assets:
            try:
                ref_rows = await self.market_repo.get_candles(symbol=ref_symbol, timeframe=timeframe, limit=lookback)
            except Exception as _exc:
                logger.debug("Silenced exception", exc_info=True)
                continue
            ref_close = [self._extract_close(row) for row in reversed(ref_rows)]
            ref_values = [float(v) for v in ref_close if isinstance(v, (int, float))]

            aligned = min(len(base_values), len(ref_values))
            if aligned < 20:
                continue

            corr = self._pearson_corr(base_values[-aligned:], ref_values[-aligned:])
            if corr is None:
                continue
            items.append(
                {
                    "symbol": ref_symbol,
                    "correlation": round(corr, 4),
                    "abs_correlation": round(abs(corr), 4),
                    "samples": aligned,
                }
            )

        if not items:
            return {"count": 0, "avg_abs_corr": 0.0, "max_abs_corr": 0.0, "items": []}

        avg_abs_corr = sum(item["abs_correlation"] for item in items) / len(items)
        max_abs_corr = max(item["abs_correlation"] for item in items)
        return {
            "count": len(items),
            "avg_abs_corr": round(avg_abs_corr, 4),
            "max_abs_corr": round(max_abs_corr, 4),
            "items": items,
        }

    async def recommend(self, user_id: str, body: DecisionRecommendRequest) -> dict:
        """
        Build a recommendation from prediction + risk + portfolio context,
        then persist decision history for audit/feedback.
        """
        await self._continuous_recalibration_if_needed(
            user_id=user_id,
            symbol=body.symbol,
            timeframe=body.timeframe,
        )

        server_portfolio = await self._resolve_server_portfolio_context(user_id=user_id, symbol=body.symbol)
        if server_portfolio:
            body.portfolio_value = float(server_portfolio["portfolio_value"])
            body.current_exposure_pct = float(server_portfolio["current_exposure_pct"])
            body.peak_portfolio_value = float(server_portfolio["peak_portfolio_value"])
            body.current_portfolio_value = float(server_portfolio["current_portfolio_value"])

        prediction_result = await self.prediction_orchestrator.predict(
            symbol=body.symbol,
            timeframe=body.timeframe,
            model_type="ensemble",
        )

        risk_result = await self.risk_orchestrator.evaluate(
            symbol=body.symbol,
            timeframe=body.timeframe,
            portfolio_value=body.portfolio_value,
            current_exposure_pct=body.current_exposure_pct,
            peak_portfolio_value=body.peak_portfolio_value,
            current_portfolio_value=body.current_portfolio_value,
            risk_per_trade_pct=body.risk_per_trade_pct,
            max_exposure_pct=body.max_exposure_pct,
            max_drawdown_pct=body.max_drawdown_pct,
        )

        recommendation = await self._build_recommendation(
            user_id=user_id,
            body=body,
            prediction_result=prediction_result,
            risk_result=risk_result,
        )

        history_doc = DecisionHistoryDocument(
            user_id=user_id,
            recommendation=recommendation,
        )
        history_payload = history_doc.model_dump(mode="python")
        guard = getattr(self, "compliance_guard", None)
        if guard is not None:
            history_payload = guard.scrub_payload(history_payload)
            history_payload["compliance"] = guard.classify_payload(history_payload)
        await self.history_repo.create_entry(history_payload)
        await self.history_repo.append_immutable_audit_record(
            signal_id=recommendation.signal_id,
            user_id=user_id,
            model_version=str((prediction_result or {}).get("model_version") or "unknown"),
            inputs={
                "symbol": body.symbol,
                "timeframe": body.timeframe,
                "portfolio_value": body.portfolio_value,
                "current_exposure_pct": body.current_exposure_pct,
            },
            output=recommendation.model_dump(mode="json"),
            explanation={
                "why_now": recommendation.reasons[:3],
                "risk_gate": recommendation.risk_gate.model_dump(mode="json"),
            },
        )

        await self._publish_realtime_event(
            user_id=user_id,
            event_type="decision_recommendation",
            payload={
                "symbol": body.symbol,
                "timeframe": body.timeframe,
                "recommendation": recommendation.model_dump(mode="json"),
                "risk_gate": recommendation.risk_gate.model_dump(mode="json"),
            },
        )

        return {
            "status": "recommended",
            "recommendation": recommendation.model_dump(mode="json"),
            "prediction_context": {
                "status": prediction_result.get("status"),
                "source": prediction_result.get("source", "unknown"),
            },
            "risk_context": {
                "risk_score": risk_result.get("risk_score"),
                "risk_level": risk_result.get("risk_level"),
            },
        }

    async def _build_recommendation(
        self,
        user_id: str,
        body: DecisionRecommendRequest,
        prediction_result: dict,
        risk_result: dict,
    ) -> DecisionRecommendation:
        adaptive = await self._get_adaptive_profile(
            user_id=user_id,
            symbol=body.symbol,
            timeframe=body.timeframe,
        )

        prediction = str(prediction_result.get("prediction", "neutral"))
        prediction_confidence = float(prediction_result.get("confidence", 0.5) or 0.5)

        risk_score = float(risk_result.get("risk_score", 50.0) or 50.0)
        risk_penalty = max(0.0, min(1.0, 1.0 - (risk_score / 100.0)))

        prediction_weight = float(adaptive.get("prediction_weight", self.config.default_prediction_weight) or self.config.default_prediction_weight)
        risk_weight = float(adaptive.get("risk_weight", self.config.default_risk_weight) or self.config.default_risk_weight)

        blended_confidence = max(
            0.0,
            min(1.0, (prediction_confidence * prediction_weight) + (risk_penalty * risk_weight)),
        )
        if blended_confidence < float(settings.ml_confidence_min_trade_threshold):
            # Governance floor: below this threshold we force conservative "wait".
            prediction = "neutral"

        action = self._decide_action(
            prediction,
            blended_confidence,
            threshold=float(adaptive.get("buy_sell_confidence_threshold", self.config.default_buy_sell_confidence_threshold) or self.config.default_buy_sell_confidence_threshold),
            wait_threshold=float(adaptive.get("wait_confidence_threshold", self.config.default_wait_confidence_threshold) or self.config.default_wait_confidence_threshold),
        )

        allocation = risk_result.get("allocation") or {}
        target_exposure = float(
            allocation.get("target_exposure_pct", body.current_exposure_pct) or body.current_exposure_pct
        )
        current_exposure = float(body.current_exposure_pct)

        if action == "buy":
            position_size_pct = max(0.0, target_exposure - current_exposure)
        elif action == "sell":
            position_size_pct = max(0.0, current_exposure - target_exposure)
        else:
            position_size_pct = 0.0

        per_action_multiplier = adaptive.get("per_action_multiplier") or {}
        action_multiplier = float(per_action_multiplier.get(action, self.config.default_per_action_multiplier) or self.config.default_per_action_multiplier)
        position_size_pct *= float(adaptive.get("position_size_multiplier", self.config.default_position_size_multiplier) or self.config.default_position_size_multiplier) * action_multiplier

        stop_block = risk_result.get("stop_loss") or {}
        stop_loss = stop_block.get("stop_loss_price")
        take_profit = stop_block.get("take_profit_price")

        reasons = self._build_reasons(prediction_result, risk_result, blended_confidence)
        correlation_overlay = await self._get_correlation_overlay(symbol=body.symbol, timeframe=body.timeframe)
        if correlation_overlay.get("count", 0) > 0:
            avg_abs_corr = float(correlation_overlay.get("avg_abs_corr", 0.0) or 0.0)
            max_abs_corr = float(correlation_overlay.get("max_abs_corr", 0.0) or 0.0)
            penalty_coeff = float(settings.decision_correlation_penalty_coeff)
            penalty_floor = float(settings.decision_correlation_penalty_floor)
            corr_penalty = self._clamp(1.0 - (avg_abs_corr * penalty_coeff), penalty_floor, 1.0)
            if action in ("buy", "sell"):
                position_size_pct *= corr_penalty
            reasons.append(
                "Correlation overlay: "
                f"avg_abs={avg_abs_corr:.2f}, max_abs={max_abs_corr:.2f}, size_penalty={corr_penalty:.2f}"
            )
            if max_abs_corr >= float(settings.decision_correlation_high_threshold):
                reasons.append("High cross-asset co-movement detected; concentration risk controls tightened")
        reasons.append(
            "Adaptive weights: "
            f"pred={prediction_weight:.2f}, risk={risk_weight:.2f}, "
            f"threshold={float(adaptive.get('buy_sell_confidence_threshold', self.config.default_buy_sell_confidence_threshold) or self.config.default_buy_sell_confidence_threshold):.2f}"
        )
        risk_gate = self._evaluate_risk_gate(
            action=action,
            confidence=blended_confidence,
            risk_score=risk_score,
            current_exposure_pct=current_exposure,
            max_exposure_pct=body.max_exposure_pct,
            drawdown_breach=bool((risk_result.get("drawdown") or {}).get("breach", False)),
            position_size_pct=position_size_pct,
        )
        if risk_score >= float(settings.ml_risk_score_block_threshold):
            risk_gate.status = "blocked"
            risk_gate.blocked_reasons.append("ML governance blocked execution due to elevated risk score")

        if risk_gate.status == "blocked":
            action = "wait"
            position_size_pct = 0.0
            stop_loss = None
            take_profit = None
            reasons.append("Risk gate blocked execution; action forced to wait")
        elif risk_gate.status == "adjusted":
            forced_action = risk_gate.adjusted_fields.get("forced_action")
            if forced_action == "wait":
                action = "wait"
                stop_loss = None
                take_profit = None
            adjusted_size = risk_gate.adjusted_fields.get("position_size_pct")
            if isinstance(adjusted_size, (int, float)):
                position_size_pct = float(adjusted_size)

        return DecisionRecommendation(
            signal_id=f"sig_dec_{uuid.uuid4().hex[:10]}",
            timestamp=datetime.now(timezone.utc),
            symbol=body.symbol,
            timeframe=body.timeframe,
            action=action,
            confidence=round(blended_confidence, 4),
            position_size_pct=round(max(0.0, min(100.0, position_size_pct)), 4),
            stop_loss=float(stop_loss) if stop_loss is not None else None,
            take_profit=float(take_profit) if take_profit is not None else None,
            reasons=reasons,
            risk_gate=risk_gate,
        )

    def _decide_action(
        self,
        prediction: str,
        confidence: float,
        threshold: float,
        wait_threshold: float,
    ) -> str:
        if prediction == "bullish" and confidence >= threshold:
            return "buy"
        if prediction == "bearish" and confidence >= threshold:
            return "sell"
        if confidence < wait_threshold:
            return "wait"
        return "wait"

    @staticmethod
    def _build_reasons(prediction_result: dict, risk_result: dict, confidence: float) -> list[str]:
        reasons = []
        prediction = prediction_result.get("prediction", "neutral")
        pred_conf = float(prediction_result.get("confidence", 0.0) or 0.0)
        source = prediction_result.get("source", "unknown")

        reasons.append(f"Prediction={prediction} (source={source}, confidence={pred_conf:.2f})")

        risk_score = float(risk_result.get("risk_score", 0.0) or 0.0)
        risk_level = risk_result.get("risk_level", "unknown")
        reasons.append(f"Risk score={risk_score:.1f}/100 ({risk_level})")

        drawdown = risk_result.get("drawdown") or {}
        if "drawdown_pct" in drawdown:
            reasons.append(
                f"Portfolio drawdown={float(drawdown.get('drawdown_pct', 0.0)):.2f}%"
            )

        reasons.append(f"Blended decision confidence={confidence:.2f}")
        return reasons

    def _evaluate_risk_gate(
        self,
        action: str,
        confidence: float,
        risk_score: float,
        current_exposure_pct: float,
        max_exposure_pct: float,
        drawdown_breach: bool,
        position_size_pct: float,
    ) -> DecisionRiskGate:
        blocked_reasons: list[str] = []
        adjusted_fields: dict[str, float | str] = {}

        if drawdown_breach:
            blocked_reasons.append("Drawdown threshold breached")

        if action == "buy" and current_exposure_pct >= max_exposure_pct:
            blocked_reasons.append("Max exposure reached for this asset")

        if risk_score >= self.config.risk_gate_blocked_score_threshold:
            blocked_reasons.append("Risk score is extreme")

        if blocked_reasons:
            return DecisionRiskGate(
                status="blocked",
                blocked_reasons=blocked_reasons,
                adjusted_fields=adjusted_fields,
            )

        # Soft adjustments
        adjusted = False

        if action == "buy" and current_exposure_pct >= (self.config.risk_gate_near_exposure_ratio * max_exposure_pct):
            remaining_capacity = max(0.0, max_exposure_pct - current_exposure_pct)
            adjusted_fields["position_size_pct"] = round(min(position_size_pct, remaining_capacity), 4)
            adjusted_fields["reason_exposure"] = "Exposure near cap; size reduced"
            adjusted = True

        if risk_score >= self.config.risk_gate_high_score_threshold:
            adjusted_fields["position_size_pct"] = round(
                min(
                    float(adjusted_fields.get("position_size_pct", position_size_pct)),
                    position_size_pct * self.config.risk_gate_size_reduction_multiplier,
                ),
                4,
            )
            adjusted_fields["reason_risk"] = "High risk score; size reduced by configured multiplier"
            adjusted = True

        if confidence < self.config.risk_gate_low_confidence_wait_threshold:
            adjusted_fields["forced_action"] = "wait"
            adjusted_fields["position_size_pct"] = 0.0
            adjusted_fields["reason_confidence"] = "Low confidence; action downgraded to wait"
            adjusted = True

        if adjusted_fields.get("forced_action") == "wait":
            return DecisionRiskGate(
                status="adjusted",
                blocked_reasons=[],
                adjusted_fields=adjusted_fields,
            )

        return DecisionRiskGate(
            status="adjusted" if adjusted else "pass",
            blocked_reasons=[],
            adjusted_fields=adjusted_fields,
        )

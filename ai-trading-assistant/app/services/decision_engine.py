"""
Decision Engine Service
Combines prediction + risk + portfolio context into actionable recommendations.
"""
import logging
import uuid
import asyncio
import smtplib
import math
from dataclasses import dataclass
from email.message import EmailMessage
from collections import defaultdict
from datetime import datetime, timezone, timedelta

import httpx
from motor.motor_asyncio import AsyncIOMotorDatabase

from opentelemetry import trace

from app.core.tracing import get_tracer, set_trace_user_id, set_trace_symbol, set_trace_timeframe, set_trace_decision_id

from app.models.decisions import (
    ConfidenceAlertItem,
    ConfidenceAlertPreferences,
    DecisionHistoryDocument,
    DecisionExplainabilityStandard,
    DecisionOutcomeUpdateRequest,
    DecisionRecommendRequest,
    DecisionRecommendation,
    DecisionRiskGate,
    ConfidenceCalibrationBin,
    ConfidenceCalibrationReport,
    ConfidenceDriftMonitor,
    SignalQualityReport,
    SignalQualityBucket,
)
from app.config import settings
from app.services.decision_event_bus import get_decision_event_bus
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.decision_history_repo import DecisionHistoryRepository
from app.services.orchestrators import PredictionOrchestrator, RiskOrchestrator
from app.services.strategy_engine import StrategyService

logger = logging.getLogger(__name__)

_RECALIBRATION_LOCKS: dict[str, asyncio.Lock] = {}
_RECALIBRATION_LOCKS_GUARD = asyncio.Lock()


@dataclass
class PredictionStageResult:
    prediction_result: dict


@dataclass
class RiskStageResult:
    risk_result: dict
    risk_error: str | None


@dataclass
class RiskGateStageResult:
    recommendation: DecisionRecommendation | None
    risk_result: dict


@dataclass
class SizingStageResult:
    recommendation: DecisionRecommendation
    strategy_consensus: dict


@dataclass
class PersistenceStageResult:
    recommendation: DecisionRecommendation


@dataclass
class AlertsStageResult:
    dispatched: int


@dataclass
class PublishStageResult:
    published: bool


class DecisionEngineService:
    """Builds recommendations and stores decision audit history."""

    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.config = settings.get_decision_engine_config()
        self.market_repo = MarketDataRepository(db)
        self.prediction_orchestrator = PredictionOrchestrator(db)
        self.risk_orchestrator = RiskOrchestrator(db)
        self.strategy_service = StrategyService(db)
        self.history_repo = DecisionHistoryRepository(db)
        self.tracer = get_tracer()

    async def _publish_realtime_event(self, user_id: str, event_type: str, payload: dict) -> None:
        try:
            bus = get_decision_event_bus()
            await bus.publish(
                user_id=user_id,
                event={
                    "type": "decision_event",
                    "event_type": event_type,
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "payload": payload,
                },
            )
        except Exception:
            logger.warning("decision_realtime_event_publish_failed", exc_info=True)

    @staticmethod
    def _clamp(value: float, low: float, high: float) -> float:
        return max(low, min(value, high))

    @staticmethod
    def _to_utc(value: datetime | str | None) -> datetime | None:
        if isinstance(value, datetime):
            return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
        if isinstance(value, str):
            try:
                raw = value.replace("Z", "+00:00")
                parsed = datetime.fromisoformat(raw)
                return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)
            except Exception:
                return None
        return None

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
            except Exception:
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

    async def _get_adaptive_profile(self, user_id: str, symbol: str, timeframe: str) -> dict:
        defaults = {
            "prediction_weight": self.config.default_prediction_weight,
            "risk_weight": self.config.default_risk_weight,
            "buy_sell_confidence_threshold": self.config.default_buy_sell_confidence_threshold,
            "wait_confidence_threshold": self.config.default_wait_confidence_threshold,
            "position_size_multiplier": self.config.default_position_size_multiplier,
            "per_action_multiplier": {
                "buy": self.config.default_per_action_multiplier,
                "sell": self.config.default_per_action_multiplier,
                "wait": self.config.default_per_action_multiplier,
            },
            "sample_size_closed": 0,
            "updated_at": datetime.now(timezone.utc),
        }
        doc = await self.db["decision_adaptive_weights"].find_one(
            {
                "user_id": user_id,
                "symbol": symbol,
                "timeframe": timeframe,
            },
            {"_id": 0},
        )
        if not doc:
            return defaults
        return {
            **defaults,
            **doc,
            "per_action_multiplier": {
                **defaults["per_action_multiplier"],
                **(doc.get("per_action_multiplier") or {}),
            },
        }

    async def _stage_prediction(self, body: DecisionRecommendRequest) -> PredictionStageResult:
        with self.tracer.start_as_current_span("decision.predict"):
            prediction_result = await self.prediction_orchestrator.predict(
                symbol=body.symbol,
                timeframe=body.timeframe,
                model_type="ensemble",
            )
        return PredictionStageResult(prediction_result=prediction_result)

    async def _stage_risk(self, body: DecisionRecommendRequest) -> RiskStageResult:
        risk_error: str | None = None
        try:
            with self.tracer.start_as_current_span("decision.risk_evaluate"):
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
        except Exception as exc:
            risk_result = {}
            risk_error = str(exc)

        return RiskStageResult(risk_result=risk_result, risk_error=risk_error)

    def _stage_risk_gate(
        self,
        body: DecisionRecommendRequest,
        prediction_result: dict,
        risk_result: dict,
        risk_error: str | None,
    ) -> RiskGateStageResult:
        risk_status = str(risk_result.get("status", "signal") or "signal")
        risk_has_core_fields = ("risk_score" in risk_result) and ("risk_level" in risk_result)
        risk_degraded_reason: str | None = None

        if risk_error:
            risk_degraded_reason = f"risk_eval_exception:{risk_error}"
        elif risk_status in ("error", "degraded", "unavailable"):
            risk_degraded_reason = str(risk_result.get("message") or f"risk_eval_status_{risk_status}")
        elif not risk_has_core_fields:
            risk_degraded_reason = "risk_eval_missing_core_fields"

        if not risk_degraded_reason:
            return RiskGateStageResult(recommendation=None, risk_result=risk_result)

        pred = str(prediction_result.get("prediction", "neutral"))
        pred_conf = float(prediction_result.get("confidence", 0.0) or 0.0)
        reason = f"Risk evaluation degraded ({risk_degraded_reason}); fail-closed wait policy applied"
        recommendation = DecisionRecommendation(
            signal_id=f"sig_dec_{uuid.uuid4().hex[:10]}",
            timestamp=datetime.now(timezone.utc),
            symbol=body.symbol,
            timeframe=body.timeframe,
            action="wait",
            confidence=round(max(0.0, min(1.0, pred_conf)), 4),
            position_size_pct=0.0,
            stop_loss=None,
            take_profit=None,
            reasons=[
                f"Prediction={pred} (source={prediction_result.get('source', 'unknown')}, confidence={pred_conf:.2f})",
                reason,
            ],
            risk_gate=DecisionRiskGate(
                status="blocked",
                blocked_reasons=["Risk evaluation unavailable"],
                adjusted_fields={
                    "forced_action": "wait",
                    "degraded_reason": risk_degraded_reason,
                },
            ),
        )
        next_risk_result = {
            **risk_result,
            "status": "degraded",
            "degraded_reason": risk_degraded_reason,
        }
        return RiskGateStageResult(recommendation=recommendation, risk_result=next_risk_result)

    async def _stage_sizing_and_overlays(
        self,
        user_id: str,
        body: DecisionRecommendRequest,
        prediction_result: dict,
        risk_result: dict,
    ) -> SizingStageResult:
        strategy_consensus = await self._get_strategy_consensus_feature(
            user_id=user_id,
            symbol=body.symbol,
            timeframe=body.timeframe,
        )
        with self.tracer.start_as_current_span("decision.build_recommendation"):
            recommendation = await self._build_recommendation(
                user_id=user_id,
                body=body,
                prediction_result=prediction_result,
                risk_result=risk_result,
                strategy_consensus=strategy_consensus,
            )
        return SizingStageResult(
            recommendation=recommendation,
            strategy_consensus=strategy_consensus,
        )

    async def _stage_persistence(self, user_id: str, recommendation: DecisionRecommendation) -> PersistenceStageResult:
        history_doc = DecisionHistoryDocument(
            user_id=user_id,
            recommendation=recommendation,
        )
        with self.tracer.start_as_current_span("decision.persist_history"):
            await self.history_repo.create_entry(history_doc.model_dump(mode="python"))
        return PersistenceStageResult(recommendation=recommendation)

    async def _stage_alerts(self, user_id: str, recommendation: DecisionRecommendation) -> AlertsStageResult:
        # Explicit alerts stage contract for future channel dispatch expansion.
        _ = (user_id, recommendation)
        return AlertsStageResult(dispatched=0)

    async def _stage_publish(
        self,
        user_id: str,
        body: DecisionRecommendRequest,
        recommendation: DecisionRecommendation,
        strategy_consensus: dict,
    ) -> PublishStageResult:
        with self.tracer.start_as_current_span("decision.publish_realtime_event"):
            await self._publish_realtime_event(
                user_id=user_id,
                event_type="decision_recommendation",
                payload={
                    "symbol": body.symbol,
                    "timeframe": body.timeframe,
                    "recommendation": recommendation.model_dump(mode="json"),
                    "risk_gate": recommendation.risk_gate.model_dump(mode="json"),
                    "strategy_consensus": strategy_consensus,
                },
            )
        return PublishStageResult(published=True)

    async def _get_strategy_consensus_feature(self, user_id: str, symbol: str, timeframe: str) -> dict:
        try:
            return await self.strategy_service.get_signal_consensus(
                user_id=user_id,
                symbol=symbol,
                timeframe=timeframe,
                lookback_minutes=180,
                limit=200,
            )
        except Exception:
            logger.warning("decision_strategy_consensus_unavailable", exc_info=True)
            return {
                "feature": "strategy_consensus",
                "status": "unavailable",
                "symbol": symbol,
                "timeframe": timeframe,
                "signal_count": 0,
                "confirmed_count": 0,
                "pending_count": 0,
                "consensus_direction": "neutral",
                "consensus_strength": 0.0,
                "net_score": 0.0,
                "lookback_minutes": 180,
            }

    async def _continuous_recalibration_if_needed(self, user_id: str, symbol: str, timeframe: str) -> None:
        profile = await self._get_adaptive_profile(user_id=user_id, symbol=symbol, timeframe=timeframe)
        updated_at = self._to_utc(profile.get("updated_at"))
        sample_size = int(profile.get("sample_size_closed", 0) or 0)
        stale = updated_at is None or (datetime.now(timezone.utc) - updated_at) >= timedelta(hours=self.config.recalibration_stale_hours)
        if sample_size >= self.config.recalibration_min_closed_samples and stale:
            await self.recalibrate_adaptive_weights(
                user_id=user_id,
                symbol=symbol,
                timeframe=timeframe,
                lookback_days=30,
                trigger="continuous",
            )

    async def _get_recalibration_lock(self, key: str) -> asyncio.Lock:
        async with _RECALIBRATION_LOCKS_GUARD:
            lock = _RECALIBRATION_LOCKS.get(key)
            if lock is None:
                lock = asyncio.Lock()
                _RECALIBRATION_LOCKS[key] = lock
            return lock

    async def recalibrate_adaptive_weights(
        self,
        user_id: str,
        symbol: str | None = None,
        timeframe: str | None = None,
        lookback_days: int = 30,
        trigger: str = "manual",
    ) -> dict:
        lock_key = f"{user_id}|{symbol or '*'}|{timeframe or '*'}"
        lock = await self._get_recalibration_lock(lock_key)
        async with lock:
            now = datetime.now(timezone.utc)
            since = now - timedelta(days=max(1, int(lookback_days)))

            query: dict = {
                "user_id": user_id,
                "created_at": {"$gte": since},
                "outcome": {"$in": ["profit", "loss", "neutral"]},
            }
            if symbol:
                query["recommendation.symbol"] = symbol
            if timeframe:
                query["recommendation.timeframe"] = timeframe

            rows = await self.history_repo.find_many(query, sort=[("created_at", -1)], limit=1200)
            if not rows:
                return {
                    "status": "insufficient_data",
                    "message": "No closed outcomes found for recalibration window",
                    "sample_size_closed": 0,
                }

            groups: dict[tuple[str, str], list[dict]] = defaultdict(list)
            for row in rows:
                rec = row.get("recommendation") or {}
                sym = str(rec.get("symbol") or "UNKNOWN/USDT")
                tf = str(rec.get("timeframe") or "1h")
                groups[(sym, tf)].append(row)

            updated_profiles: list[dict] = []
            for (sym, tf), group_rows in groups.items():
                closed_count = len(group_rows)
                if closed_count < self.config.recalibration_min_group_samples:
                    continue

                wins = 0
                confidence_sum = 0.0
                action_rows: dict[str, list[dict]] = defaultdict(list)
                for row in group_rows:
                    outcome = str(row.get("outcome") or "pending")
                    rec = row.get("recommendation") or {}
                    conf = float(rec.get("confidence", 0.0) or 0.0)
                    action = str(rec.get("action") or "wait")
                    if outcome == "profit":
                        wins += 1
                    confidence_sum += conf
                    action_rows[action].append(row)

                global_win_rate = wins / closed_count
                avg_conf = confidence_sum / closed_count if closed_count > 0 else 0.0
                calibration_gap = abs(avg_conf - global_win_rate)

                prediction_weight = self._clamp(
                self.config.formula_base_prediction_weight
                - (calibration_gap * self.config.formula_prediction_gap_coeff)
                + ((global_win_rate - self.config.formula_win_rate_center) * self.config.formula_prediction_wr_coeff),
                self.config.formula_prediction_weight_min,
                self.config.formula_prediction_weight_max,
            )
                risk_weight = round(1.0 - prediction_weight, 4)

                threshold = self._clamp(
                self.config.formula_threshold_base
                + ((self.config.formula_win_rate_center - global_win_rate) * self.config.formula_threshold_wr_coeff)
                + (calibration_gap * self.config.formula_threshold_gap_coeff),
                self.config.formula_threshold_min,
                self.config.formula_threshold_max,
            )
                wait_threshold = self._clamp(
                threshold - self.config.formula_wait_threshold_delta,
                self.config.formula_wait_threshold_floor,
                threshold,
            )

                size_multiplier = self._clamp(
                self.config.formula_size_base + (global_win_rate * self.config.formula_size_wr_coeff),
                self.config.formula_size_min,
                self.config.formula_size_max,
            )

                per_action_multiplier: dict[str, float] = {
                    "buy": self.config.default_per_action_multiplier,
                    "sell": self.config.default_per_action_multiplier,
                    "wait": self.config.default_per_action_multiplier,
                }
                for action, action_group in action_rows.items():
                    if action not in per_action_multiplier or not action_group:
                        continue
                    action_wins = sum(1 for row in action_group if str(row.get("outcome") or "") == "profit")
                    action_wr = action_wins / len(action_group)
                    ratio = (action_wr / global_win_rate) if global_win_rate > 0 else 1.0
                    per_action_multiplier[action] = round(
                        self._clamp(ratio, self.config.per_action_multiplier_min, self.config.per_action_multiplier_max),
                        4,
                    )

                profile = {
                    "user_id": user_id,
                    "symbol": sym,
                    "timeframe": tf,
                    "prediction_weight": round(prediction_weight, 4),
                    "risk_weight": risk_weight,
                    "buy_sell_confidence_threshold": round(threshold, 4),
                    "wait_confidence_threshold": round(wait_threshold, 4),
                    "position_size_multiplier": round(size_multiplier, 4),
                    "per_action_multiplier": per_action_multiplier,
                    "calibration_gap": round(calibration_gap, 4),
                    "sample_size_closed": closed_count,
                    "global_win_rate_closed": round(global_win_rate, 4),
                    "trigger": trigger,
                    "lookback_days": max(1, int(lookback_days)),
                    "updated_at": now,
                }
                await self.db["decision_adaptive_weights"].update_one(
                    {
                        "user_id": user_id,
                        "symbol": sym,
                        "timeframe": tf,
                    },
                    {"$set": profile},
                    upsert=True,
                )
                updated_profiles.append(profile)

            return {
                "status": "ok",
                "updated_profiles": len(updated_profiles),
                "items": updated_profiles,
                "trigger": trigger,
                "lookback_days": max(1, int(lookback_days)),
            }

    async def get_adaptive_weights(self, user_id: str, symbol: str, timeframe: str) -> dict:
        profile = await self._get_adaptive_profile(user_id=user_id, symbol=symbol, timeframe=timeframe)
        return {
            "status": "ok",
            "weights": profile,
        }

    async def get_what_worked_failed_dashboard(
        self,
        user_id: str,
        days: int = 30,
        symbol: str | None = None,
        timeframe: str | None = None,
        limit: int = 15,
    ) -> dict:
        now = datetime.now(timezone.utc)
        since = now - timedelta(days=max(1, int(days)))
        query: dict = {
            "user_id": user_id,
            "created_at": {"$gte": since},
            "outcome": {"$in": ["profit", "loss", "neutral"]},
        }
        if symbol:
            query["recommendation.symbol"] = symbol
        if timeframe:
            query["recommendation.timeframe"] = timeframe

        rows = await self.history_repo.find_many(query, sort=[("created_at", -1)], limit=1500)
        total_closed = len(rows)
        wins = sum(1 for row in rows if str(row.get("outcome") or "") == "profit")
        losses = sum(1 for row in rows if str(row.get("outcome") or "") == "loss")
        neutral = total_closed - wins - losses

        pattern_stats: dict[str, dict] = {}
        for row in rows:
            rec = row.get("recommendation") or {}
            outcome = str(row.get("outcome") or "pending")
            confidence = float(rec.get("confidence", 0.0) or 0.0)
            signal_id = str(rec.get("signal_id") or "")
            for reason in (rec.get("reasons") or []):
                pattern = str(reason).strip()
                if not pattern:
                    continue
                
                # Sanitize highly specific log strings into categorical recurring patterns
                lower_p = pattern.lower()
                if lower_p.startswith("prediction="):
                    if "bullish" in lower_p:
                        pattern = "Bullish Prediction"
                    elif "bearish" in lower_p:
                        pattern = "Bearish Prediction"
                    else:
                        pattern = "Neutral Prediction"
                elif lower_p.startswith("risk score="):
                    if "(high" in lower_p or "(extreme" in lower_p:
                        pattern = "High Risk Environment"
                    elif "(low" in lower_p:
                        pattern = "Low Risk Environment"
                    else:
                        pattern = "Moderate Risk Environment"
                elif lower_p.startswith("portfolio drawdown=") or \
                     lower_p.startswith("blended decision confidence=") or \
                     lower_p.startswith("adaptive weights:") or \
                     "correlation overlay" in lower_p:
                    continue
                elif lower_p.startswith("risk gate blocked") or lower_p.startswith("risk gate adjustments"):
                    pattern = "Restricted By Risk Constraints"

                bucket = pattern_stats.setdefault(
                    pattern,
                    {
                        "pattern": pattern,
                        "occurrences": 0,
                        "wins": 0,
                        "losses": 0,
                        "neutral": 0,
                        "avg_confidence": 0.0,
                        "example_decision_ids": [],
                    },
                )
                bucket["occurrences"] += 1
                bucket["avg_confidence"] += confidence
                if outcome == "profit":
                    bucket["wins"] += 1
                elif outcome == "loss":
                    bucket["losses"] += 1
                else:
                    bucket["neutral"] += 1
                if signal_id and len(bucket["example_decision_ids"]) < 3:
                    bucket["example_decision_ids"].append(signal_id)

        patterns: list[dict] = []
        for bucket in pattern_stats.values():
            closed = int(bucket["wins"] + bucket["losses"] + bucket["neutral"])
            avg_conf = (bucket["avg_confidence"] / bucket["occurrences"]) if bucket["occurrences"] > 0 else 0.0
            patterns.append(
                {
                    "pattern": bucket["pattern"],
                    "occurrences": int(bucket["occurrences"]),
                    "wins": int(bucket["wins"]),
                    "losses": int(bucket["losses"]),
                    "neutral": int(bucket["neutral"]),
                    "win_rate_closed": round((bucket["wins"] / closed), 4) if closed > 0 else 0.0,
                    "avg_confidence": round(avg_conf, 4),
                    "example_decision_ids": bucket["example_decision_ids"],
                }
            )

        worked = sorted(
            [p for p in patterns if p["occurrences"] >= 2 and p["win_rate_closed"] > 0.5],
            key=lambda p: (p["win_rate_closed"], p["occurrences"]),
            reverse=True,
        )[: max(1, int(limit))]
        failed = sorted(
            [p for p in patterns if p["occurrences"] >= 2 and p["win_rate_closed"] < 0.5],
            key=lambda p: (p["win_rate_closed"], -p["occurrences"]),
        )[: max(1, int(limit))]

        return {
            "status": "ok",
            "period": {
                "days": max(1, int(days)),
                "from": since,
                "to": now,
            },
            "summary": {
                "total_closed_signals": total_closed,
                "wins": wins,
                "losses": losses,
                "neutral": neutral,
                "win_rate_closed": round((wins / total_closed), 4) if total_closed > 0 else 0.0,
            },
            "worked_patterns": worked,
            "failed_patterns": failed,
        }

    async def recommend(self, user_id: str, body: DecisionRecommendRequest) -> dict:
        """
        Build a recommendation from prediction + risk + portfolio context,
        then persist decision history for audit/feedback.
        """
        set_trace_user_id(user_id)
        set_trace_symbol(body.symbol)
        set_trace_timeframe(body.timeframe)

        span = trace.get_current_span()
        span.set_attribute("user_id", user_id)
        span.set_attribute("symbol", body.symbol)
        span.set_attribute("timeframe", body.timeframe)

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

        prediction_stage = await self._stage_prediction(body)
        risk_stage = await self._stage_risk(body)
        risk_gate_stage = self._stage_risk_gate(
            body=body,
            prediction_result=prediction_stage.prediction_result,
            risk_result=risk_stage.risk_result,
            risk_error=risk_stage.risk_error,
        )

        risk_result = risk_gate_stage.risk_result
        strategy_consensus = {
            "feature": "strategy_consensus",
            "status": "not_applied",
            "symbol": body.symbol,
            "timeframe": body.timeframe,
            "signal_count": 0,
            "confirmed_count": 0,
            "pending_count": 0,
            "consensus_direction": "neutral",
            "consensus_strength": 0.0,
            "net_score": 0.0,
            "lookback_minutes": 180,
        }
        if risk_gate_stage.recommendation is not None:
            recommendation = risk_gate_stage.recommendation
        else:
            sizing_stage = await self._stage_sizing_and_overlays(
                user_id=user_id,
                body=body,
                prediction_result=prediction_stage.prediction_result,
                risk_result=risk_result,
            )
            recommendation = sizing_stage.recommendation
            strategy_consensus = sizing_stage.strategy_consensus

        set_trace_decision_id(recommendation.signal_id)
        span.set_attribute("decision_id", recommendation.signal_id)

        await self._stage_persistence(user_id=user_id, recommendation=recommendation)
        await self._stage_alerts(user_id=user_id, recommendation=recommendation)
        await self._stage_publish(
            user_id=user_id,
            body=body,
            recommendation=recommendation,
            strategy_consensus=strategy_consensus,
        )

        return {
            "status": "recommended",
            "recommendation": recommendation.model_dump(mode="json"),
            "prediction_context": {
                "status": prediction_stage.prediction_result.get("status"),
                "source": prediction_stage.prediction_result.get("source", "unknown"),
            },
            "risk_context": {
                "risk_score": risk_result.get("risk_score"),
                "risk_level": risk_result.get("risk_level"),
                "status": risk_result.get("status", "signal"),
                "degraded_reason": risk_result.get("degraded_reason"),
            },
            "strategy_consensus": strategy_consensus,
        }

    async def list_history(
        self,
        user_id: str,
        limit: int = 50,
        symbol: str | None = None,
        timeframe: str | None = None,
        cursor: str | None = None,
    ) -> dict:
        return await self.history_repo.get_latest_for_user(
            user_id=user_id,
            limit=limit,
            symbol=symbol,
            timeframe=timeframe,
            cursor=cursor,
        )

    async def record_outcome(
        self,
        user_id: str,
        decision_id: str,
        payload: DecisionOutcomeUpdateRequest,
    ) -> dict:
        # P0.6: Distributed tracing - record decision outcome
        set_trace_user_id(user_id)
        set_trace_decision_id(decision_id)
        with self.tracer.start_as_current_span("decision.record_outcome") as span:
            span.set_attribute("user_id", user_id)
            span.set_attribute("decision_id", decision_id)
            span.set_attribute("outcome", str(payload.outcome))
            existing = await self.history_repo.get_by_signal_id(decision_id, user_id=user_id)
        if not existing:
            return {
                "status": "not_found",
                "decision_id": decision_id,
            }

        modified = await self.history_repo.update_outcome(
            signal_id=decision_id,
            user_id=user_id,
            outcome=payload.outcome,
            user_action=payload.user_action,
        )

        rec = existing.get("recommendation") or {}
        recalibration = await self.recalibrate_adaptive_weights(
            user_id=user_id,
            symbol=rec.get("symbol"),
            timeframe=rec.get("timeframe"),
            lookback_days=30,
            trigger="outcome_update",
        )

        return {
            "status": "updated" if modified else "unchanged",
            "decision_id": decision_id,
            "outcome": payload.outcome,
            "user_action": payload.user_action,
            "recalibration": {
                "status": recalibration.get("status"),
                "updated_profiles": recalibration.get("updated_profiles", 0),
            },
        }

    async def get_signal_quality_report(
        self,
        user_id: str,
        symbol: str | None = None,
        timeframe: str | None = None,
    ) -> dict:
        rows = await self.history_repo.get_signal_quality_report(
            user_id=user_id,
            symbol=symbol,
            timeframe=timeframe,
        )

        buckets: list[SignalQualityBucket] = []
        total_signals = 0
        total_closed = 0
        total_wins = 0
        total_losses = 0
        total_neutral = 0

        for row in rows:
            closed = int(row.get("closed", 0) or 0)
            wins = int(row.get("wins", 0) or 0)
            losses = int(row.get("losses", 0) or 0)
            neutral = int(row.get("neutral", 0) or 0)

            bucket = SignalQualityBucket(
                signal_type=str(row.get("_id") or "wait"),
                total=int(row.get("total", 0) or 0),
                closed=closed,
                pending=int(row.get("pending", 0) or 0),
                wins=wins,
                losses=losses,
                neutral=neutral,
                win_rate_closed=round((wins / closed), 4) if closed > 0 else 0.0,
                avg_confidence=round(float(row.get("avg_confidence", 0.0) or 0.0), 4),
                avg_position_size_pct=round(float(row.get("avg_position_size_pct", 0.0) or 0.0), 4),
            )
            buckets.append(bucket)

            total_signals += bucket.total
            total_closed += bucket.closed
            total_wins += bucket.wins
            total_losses += bucket.losses
            total_neutral += bucket.neutral

        report = SignalQualityReport(
            total_signals=total_signals,
            closed_signals=total_closed,
            wins=total_wins,
            losses=total_losses,
            neutral=total_neutral,
            win_rate_closed=round((total_wins / total_closed), 4) if total_closed > 0 else 0.0,
            buckets=buckets,
        )

        return {
            "status": "ok",
            "report": report.model_dump(mode="json"),
        }

    def _build_calibration_report_from_rows(self, rows: list[dict], bins: int) -> ConfidenceCalibrationReport:
        bins = max(self.config.calibration_bins_min, min(int(bins), self.config.calibration_bins_max))
        bucket_rows: list[list[dict]] = [[] for _ in range(bins)]

        total_closed = 0
        total_conf = 0.0
        total_wins = 0

        for row in rows:
            outcome = str(row.get("outcome") or "pending")
            if outcome not in {"profit", "loss", "neutral"}:
                continue
            rec = row.get("recommendation") or {}
            conf = float(rec.get("confidence", 0.0) or 0.0)
            conf = max(0.0, min(conf, 1.0))
            idx = min(int(conf * bins), bins - 1)
            bucket_rows[idx].append(row)

            total_closed += 1
            total_conf += conf
            if outcome == "profit":
                total_wins += 1

        ece = 0.0
        calibration_bins: list[ConfidenceCalibrationBin] = []
        for idx, bucket in enumerate(bucket_rows):
            low = idx / bins
            high = (idx + 1) / bins
            closed = len(bucket)
            if closed == 0:
                calibration_bins.append(
                    ConfidenceCalibrationBin(
                        confidence_range=f"{low:.2f}-{high:.2f}",
                        closed=0,
                        wins=0,
                        observed_win_rate=0.0,
                        avg_confidence=0.0,
                        calibration_gap=0.0,
                    )
                )
                continue

            wins = 0
            conf_sum = 0.0
            for row in bucket:
                outcome = str(row.get("outcome") or "pending")
                rec = row.get("recommendation") or {}
                conf = float(rec.get("confidence", 0.0) or 0.0)
                conf_sum += conf
                if outcome == "profit":
                    wins += 1

            observed_wr = wins / closed
            avg_conf = conf_sum / closed
            gap = abs(avg_conf - observed_wr)
            ece += gap * (closed / total_closed) if total_closed > 0 else 0.0
            calibration_bins.append(
                ConfidenceCalibrationBin(
                    confidence_range=f"{low:.2f}-{high:.2f}",
                    closed=closed,
                    wins=wins,
                    observed_win_rate=round(observed_wr, 4),
                    avg_confidence=round(avg_conf, 4),
                    calibration_gap=round(gap, 4),
                )
            )

        return ConfidenceCalibrationReport(
            total_closed_signals=total_closed,
            bins=calibration_bins,
            avg_confidence=round((total_conf / total_closed), 4) if total_closed > 0 else 0.0,
            observed_win_rate=round((total_wins / total_closed), 4) if total_closed > 0 else 0.0,
            expected_calibration_error=round(ece, 4),
        )

    async def get_confidence_calibration_report(
        self,
        user_id: str,
        days: int = 30,
        symbol: str | None = None,
        timeframe: str | None = None,
        bins: int = 10,
    ) -> dict:
        now = datetime.now(timezone.utc)
        since = now - timedelta(days=max(1, int(days)))
        query: dict = {
            "user_id": user_id,
            "created_at": {"$gte": since},
            "outcome": {"$in": ["profit", "loss", "neutral"]},
        }
        if symbol:
            query["recommendation.symbol"] = symbol
        if timeframe:
            query["recommendation.timeframe"] = timeframe

        bins = max(self.config.calibration_bins_min, min(int(bins), self.config.calibration_bins_max))
        rows = await self.history_repo.find_many(query, sort=[("created_at", -1)], limit=2000)
        report = self._build_calibration_report_from_rows(rows, bins)
        return {
            "status": "ok",
            "period": {
                "days": max(1, int(days)),
                "from": since,
                "to": now,
            },
            "report": report.model_dump(mode="json"),
        }

    async def get_confidence_drift_monitor(
        self,
        user_id: str,
        days: int = 60,
        symbol: str | None = None,
        timeframe: str | None = None,
        bins: int = 10,
    ) -> dict:
        total_days = max(self.config.drift_min_total_days, int(days))
        now = datetime.now(timezone.utc)
        split_days = max(self.config.drift_min_split_days, total_days // 2)
        bins = max(self.config.calibration_bins_min, min(int(bins), self.config.calibration_bins_max))

        baseline_from = now - timedelta(days=total_days)
        baseline_to = now - timedelta(days=split_days)
        recent_from = baseline_to

        common_query: dict = {
            "user_id": user_id,
            "outcome": {"$in": ["profit", "loss", "neutral"]},
        }
        if symbol:
            common_query["recommendation.symbol"] = symbol
        if timeframe:
            common_query["recommendation.timeframe"] = timeframe

        baseline_query = {
            **common_query,
            "created_at": {"$gte": baseline_from, "$lt": baseline_to},
        }
        recent_query = {
            **common_query,
            "created_at": {"$gte": recent_from, "$lte": now},
        }

        baseline_rows = await self.history_repo.find_many(baseline_query, sort=[("created_at", -1)], limit=2500)
        recent_rows = await self.history_repo.find_many(recent_query, sort=[("created_at", -1)], limit=2500)

        baseline_report = self._build_calibration_report_from_rows(baseline_rows, bins)
        recent_report = self._build_calibration_report_from_rows(recent_rows, bins)

        confidence_shift = round(recent_report.avg_confidence - baseline_report.avg_confidence, 4)
        win_rate_shift = round(recent_report.observed_win_rate - baseline_report.observed_win_rate, 4)
        ece_shift = round(recent_report.expected_calibration_error - baseline_report.expected_calibration_error, 4)

        drift_detected = (
            abs(confidence_shift) >= self.config.drift_confidence_shift_threshold
            or abs(win_rate_shift) >= self.config.drift_win_rate_shift_threshold
            or abs(ece_shift) >= self.config.drift_ece_shift_threshold
        )

        monitor = ConfidenceDriftMonitor(
            baseline_window_days=total_days - split_days,
            recent_window_days=split_days,
            baseline_avg_confidence=baseline_report.avg_confidence,
            recent_avg_confidence=recent_report.avg_confidence,
            baseline_win_rate=baseline_report.observed_win_rate,
            recent_win_rate=recent_report.observed_win_rate,
            baseline_ece=baseline_report.expected_calibration_error,
            recent_ece=recent_report.expected_calibration_error,
            confidence_shift=confidence_shift,
            win_rate_shift=win_rate_shift,
            ece_shift=ece_shift,
            drift_detected=drift_detected,
        )

        return {
            "status": "ok",
            "monitor": monitor.model_dump(mode="json"),
            "baseline_report": baseline_report.model_dump(mode="json"),
            "recent_report": recent_report.model_dump(mode="json"),
        }

    async def get_explainability_standard(
        self,
        user_id: str,
        decision_id: str,
    ) -> dict:
        row = await self.history_repo.get_by_signal_id(signal_id=decision_id, user_id=user_id)
        if not row:
            return {
                "status": "not_found",
                "decision_id": decision_id,
            }

        rec = row.get("recommendation", {})
        action = str(rec.get("action", "wait"))
        confidence = float(rec.get("confidence", 0.0) or 0.0)
        position_size_pct = float(rec.get("position_size_pct", 0.0) or 0.0)
        risk_gate = rec.get("risk_gate") or {}

        why_now = []
        reasons = rec.get("reasons") or []
        if reasons:
            why_now.extend([str(r) for r in reasons[:3]])
        if confidence >= self.config.explainability_high_confidence_threshold:
            why_now.append("Confidence is high relative to default execution threshold")
        elif confidence < self.config.explainability_low_confidence_threshold:
            why_now.append("Confidence is low; recommendation should be treated defensively")

        size_rationale = []
        if action == "wait":
            size_rationale.append("No size allocated because action is wait")
        elif position_size_pct <= 0:
            size_rationale.append("Position size reduced to zero by risk constraints")
        else:
            size_rationale.append("Position size derived from target exposure and risk adjustments")
        adjusted_fields = risk_gate.get("adjusted_fields") or {}
        if adjusted_fields:
            size_rationale.append("Risk gate adjustments were applied to sizing")

        why_size: dict[str, float | str | list[str]] = {
            "action": action,
            "position_size_pct": round(position_size_pct, 4),
            "rationale": size_rationale,
        }

        why_risk: dict[str, str | list[str] | dict[str, float | str]] = {
            "risk_gate_status": str(risk_gate.get("status", "pass")),
            "blocked_reasons": [str(x) for x in (risk_gate.get("blocked_reasons") or [])],
            "adjusted_fields": {
                str(k): (float(v) if isinstance(v, (int, float)) else str(v))
                for k, v in adjusted_fields.items()
            },
        }

        why_not_alternative = self._build_alternative_explanations(
            action=action,
            confidence=confidence,
            risk_gate=risk_gate,
            reasons=[str(x) for x in reasons],
        )

        standard = DecisionExplainabilityStandard(
            decision_id=str(rec.get("signal_id") or decision_id),
            symbol=str(rec.get("symbol") or "UNKNOWN/USDT"),
            timeframe=str(rec.get("timeframe") or "1h"),
            why_now=why_now,
            why_size=why_size,
            why_risk=why_risk,
            why_not_alternative=why_not_alternative,
        )

        return {
            "status": "ok",
            "explainability": standard.model_dump(mode="json"),
        }

    async def get_confidence_alert_preferences(self, user_id: str) -> dict:
        defaults = ConfidenceAlertPreferences().model_dump(mode="json")
        row = await self.db["decision_alert_preferences"].find_one({"user_id": user_id}, {"_id": 0})
        if not row:
            return {
                "status": "ok",
                "preferences": defaults,
            }

        prefs = {
            **defaults,
            "enabled": bool(row.get("enabled", defaults["enabled"])),
            "threshold": float(row.get("threshold", defaults["threshold"])),
            "comparator": str(row.get("comparator", defaults["comparator"])),
            "include_wait": bool(row.get("include_wait", defaults["include_wait"])),
            "symbol": row.get("symbol"),
            "timeframe": row.get("timeframe"),
            "delivery_channels": row.get("delivery_channels") or defaults["delivery_channels"],
            "email": row.get("email"),
            "webhook_url": row.get("webhook_url"),
        }
        return {
            "status": "ok",
            "preferences": prefs,
        }

    async def update_confidence_alert_preferences(
        self,
        user_id: str,
        preferences: ConfidenceAlertPreferences,
    ) -> dict:
        now = datetime.now(timezone.utc)
        payload = {
            "user_id": user_id,
            **preferences.model_dump(mode="json"),
            "updated_at": now,
        }
        await self.db["decision_alert_preferences"].update_one(
            {"user_id": user_id},
            {"$set": payload},
            upsert=True,
        )
        return {
            "status": "updated",
            "preferences": preferences.model_dump(mode="json"),
        }

    @staticmethod
    def _safe_float(value: object) -> float | None:
        try:
            if value is None:
                return None
            return float(value)
        except Exception:
            return None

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
            except Exception:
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
            except Exception:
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

    @staticmethod
    def _infer_prediction_direction(reasons: list[str]) -> str:
        for reason in reasons:
            text = str(reason)
            if "Prediction=bullish" in text:
                return "bullish"
            if "Prediction=bearish" in text:
                return "bearish"
        return "neutral"

    def _build_alternative_explanations(
        self,
        *,
        action: str,
        confidence: float,
        risk_gate: dict,
        reasons: list[str],
    ) -> list[str]:
        direction = self._infer_prediction_direction(reasons)
        gate_status = str(risk_gate.get("status", "pass"))
        adjusted_fields = risk_gate.get("adjusted_fields") or {}
        forced_wait = adjusted_fields.get("forced_action") == "wait"

        buy_score = confidence * (1.0 if direction == "bullish" else (0.55 if direction == "neutral" else 0.30))
        sell_score = confidence * (1.0 if direction == "bearish" else (0.55 if direction == "neutral" else 0.30))
        wait_score = 1.0 - confidence

        if gate_status == "blocked":
            buy_score *= 0.15
            sell_score *= 0.15
            wait_score = min(1.0, wait_score + 0.40)
        elif forced_wait:
            buy_score *= 0.35
            sell_score *= 0.35
            wait_score = min(1.0, wait_score + 0.25)

        scores = {
            "buy": round(buy_score, 4),
            "sell": round(sell_score, 4),
            "wait": round(wait_score, 4),
        }
        chosen_score = scores.get(action, 0.0)

        lines: list[str] = []
        for alt in ("buy", "sell", "wait"):
            if alt == action:
                continue
            alt_score = scores.get(alt, 0.0)
            delta = round(chosen_score - alt_score, 4)
            rationale_bits: list[str] = [f"{action.upper()} score={chosen_score:.2f} vs {alt.upper()} score={alt_score:.2f} (delta={delta:.2f})"]
            if direction in ("bullish", "bearish") and alt in ("buy", "sell"):
                rationale_bits.append(f"direction={direction}")
            if gate_status in ("blocked", "adjusted"):
                rationale_bits.append(f"risk_gate={gate_status}")
            blocked = risk_gate.get("blocked_reasons") or []
            if blocked and gate_status == "blocked":
                rationale_bits.append(f"blocked_reasons={'; '.join(str(x) for x in blocked[:2])}")
            lines.append("; ".join(rationale_bits))
        return lines

    async def _send_email_alert(self, recipient: str, subject: str, body: str) -> str:
        if not settings.decision_alert_email_enabled:
            raise RuntimeError("email_adapter_disabled")
        if not settings.decision_alert_email_smtp_host or not settings.decision_alert_email_from:
            raise RuntimeError("email_adapter_not_configured")

        msg = EmailMessage()
        msg["From"] = settings.decision_alert_email_from
        msg["To"] = recipient
        msg["Subject"] = subject
        msg.set_content(body)

        def _send() -> None:
            if settings.decision_alert_email_use_ssl:
                with smtplib.SMTP_SSL(
                    settings.decision_alert_email_smtp_host,
                    settings.decision_alert_email_smtp_port,
                    timeout=15,
                ) as server:
                    if settings.decision_alert_email_smtp_username:
                        server.login(settings.decision_alert_email_smtp_username, settings.decision_alert_email_smtp_password)
                    server.send_message(msg)
                return

            with smtplib.SMTP(
                settings.decision_alert_email_smtp_host,
                settings.decision_alert_email_smtp_port,
                timeout=15,
            ) as server:
                if settings.decision_alert_email_use_starttls:
                    server.starttls()
                if settings.decision_alert_email_smtp_username:
                    server.login(settings.decision_alert_email_smtp_username, settings.decision_alert_email_smtp_password)
                server.send_message(msg)

        await asyncio.to_thread(_send)
        return "smtp_sent"

    async def _deliver_alert_channel(
        self,
        *,
        user_id: str,
        alert_id: str,
        decision_id: str,
        symbol: str,
        timeframe: str,
        confidence: float,
        threshold: float,
        message: str,
        channel: str,
        prefs: dict,
    ) -> dict[str, str]:
        now = datetime.now(timezone.utc)
        transitions: list[dict] = [{"status": "pending", "at": now}]

        existing_sent = await self.db["decision_alert_delivery_log"].find_one(
            {
                "user_id": user_id,
                "alert_id": alert_id,
                "channel": channel,
                "status": "sent",
            },
            {"_id": 1},
        )
        if existing_sent:
            status = "skipped"
            reason = "already_sent"
            transitions.append({"status": status, "at": datetime.now(timezone.utc), "reason": reason})
            await self.db["decision_alert_delivery_log"].insert_one(
                {
                    "alert_id": alert_id,
                    "decision_id": decision_id,
                    "user_id": user_id,
                    "channel": channel,
                    "status": status,
                    "reason": reason,
                    "symbol": symbol,
                    "timeframe": timeframe,
                    "confidence": round(confidence, 4),
                    "threshold": threshold,
                    "attempt_count": 0,
                    "transitions": transitions,
                    "created_at": datetime.now(timezone.utc),
                }
            )
            return {"channel": channel, "status": status, "reason": reason}

        status = "failed"
        reason = "delivery_failed"
        attempt_count = 0
        response_summary = ""
        max_attempts = max(1, int(settings.decision_alert_delivery_retry_max_attempts))

        for attempt in range(1, max_attempts + 1):
            attempt_count = attempt
            try:
                if channel == "in_app":
                    response_summary = "in_app_published"
                elif channel == "email":
                    recipient = str(prefs.get("email") or "").strip()
                    if not recipient:
                        raise RuntimeError("missing_email")
                    response_summary = await self._send_email_alert(
                        recipient=recipient,
                        subject=f"Trading Alert: {symbol} {timeframe}",
                        body=message,
                    )
                elif channel == "webhook":
                    webhook_url = str(prefs.get("webhook_url") or "").strip()
                    if not webhook_url:
                        raise RuntimeError("missing_webhook_url")
                    payload = {
                        "alert_id": alert_id,
                        "decision_id": decision_id,
                        "user_id": user_id,
                        "symbol": symbol,
                        "timeframe": timeframe,
                        "confidence": round(confidence, 4),
                        "threshold": threshold,
                        "message": message,
                        "channel": channel,
                        "sent_at": datetime.now(timezone.utc).isoformat(),
                    }
                    async with httpx.AsyncClient(timeout=settings.decision_alert_webhook_timeout_seconds) as client:
                        webhook_response = await client.post(webhook_url, json=payload)
                        webhook_response.raise_for_status()
                        response_summary = f"http_{webhook_response.status_code}"
                else:
                    raise RuntimeError("unsupported_channel")

                status = "sent"
                reason = "ok"
                transitions.append(
                    {
                        "status": status,
                        "at": datetime.now(timezone.utc),
                        "attempt": attempt,
                        "provider": response_summary,
                    }
                )
                break
            except Exception as exc:
                reason = str(exc)
                transitions.append(
                    {
                        "status": "retrying" if attempt < max_attempts else "failed",
                        "at": datetime.now(timezone.utc),
                        "attempt": attempt,
                        "reason": reason,
                    }
                )
                if attempt < max_attempts:
                    await asyncio.sleep(float(settings.decision_alert_delivery_retry_backoff_seconds) * attempt)

        await self.db["decision_alert_delivery_log"].insert_one(
            {
                "alert_id": alert_id,
                "decision_id": decision_id,
                "user_id": user_id,
                "channel": channel,
                "status": status,
                "reason": reason,
                "symbol": symbol,
                "timeframe": timeframe,
                "confidence": round(confidence, 4),
                "threshold": threshold,
                "attempt_count": attempt_count,
                "provider_response": response_summary,
                "transitions": transitions,
                "created_at": datetime.now(timezone.utc),
            }
        )

        return {"channel": channel, "status": status, "reason": reason}

    async def get_confidence_alerts(
        self,
        user_id: str,
        limit: int = 20,
    ) -> dict:
        pref_result = await self.get_confidence_alert_preferences(user_id=user_id)
        prefs = pref_result.get("preferences") or ConfidenceAlertPreferences().model_dump(mode="json")

        if not prefs.get("enabled", True):
            return {
                "status": "ok",
                "count": 0,
                "items": [],
                "preferences": prefs,
            }

        comparator = str(prefs.get("comparator", "gte"))
        threshold = float(prefs.get("threshold", 0.7))
        query: dict = {"user_id": user_id}
        if comparator == "lte":
            query["recommendation.confidence"] = {"$lte": threshold}
        else:
            query["recommendation.confidence"] = {"$gte": threshold}

        if not bool(prefs.get("include_wait", False)):
            query["recommendation.action"] = {"$ne": "wait"}

        if prefs.get("symbol"):
            query["recommendation.symbol"] = prefs.get("symbol")
        if prefs.get("timeframe"):
            query["recommendation.timeframe"] = prefs.get("timeframe")

        rows = await self.history_repo.find_many(
            query,
            sort=[("created_at", -1)],
            limit=limit,
        )

        items: list[ConfidenceAlertItem] = []
        op = ">=" if comparator == "gte" else "<="
        channels = [str(c) for c in (prefs.get("delivery_channels") or ["in_app"])]
        for row in rows:
            rec = row.get("recommendation") or {}
            confidence = float(rec.get("confidence", 0.0) or 0.0)
            action = str(rec.get("action", "wait"))
            symbol = str(rec.get("symbol", "UNKNOWN/USDT"))
            timeframe = str(rec.get("timeframe", "1h"))
            decision_id = str(rec.get("signal_id", ""))
            message = (
                f"{action.upper()} confidence {confidence:.2f} {op} threshold {threshold:.2f}"
            )

            decision_updated_at = (
                self._to_utc(row.get("updated_at"))
                or self._to_utc(row.get("created_at"))
                or datetime.now(timezone.utc)
            )
            alert_id = f"al_{decision_id or 'unknown'}_{int(decision_updated_at.timestamp())}"
            delivery_status: list[dict[str, str | float]] = []
            for channel in channels:
                try:
                    delivery = await self._deliver_alert_channel(
                        user_id=user_id,
                        alert_id=alert_id,
                        decision_id=decision_id,
                        symbol=symbol,
                        timeframe=timeframe,
                        confidence=confidence,
                        threshold=threshold,
                        message=message,
                        channel=channel,
                        prefs=prefs,
                    )
                except Exception as exc:
                    logger.warning("decision_alert_channel_delivery_failed", exc_info=True)
                    delivery = {
                        "channel": channel,
                        "status": "failed",
                        "reason": str(exc),
                    }
                delivery_status.append(
                    {
                        "channel": delivery.get("channel", channel),
                        "status": delivery.get("status", "failed"),
                        "reason": delivery.get("reason", "delivery_failed"),
                    }
                )

            items.append(
                ConfidenceAlertItem(
                    decision_id=decision_id,
                    symbol=symbol,
                    timeframe=timeframe,
                    action=action,
                    confidence=round(confidence, 4),
                    threshold=threshold,
                    comparator=comparator,
                    message=message,
                    delivery=delivery_status,
                    timestamp=self._to_utc(row.get("created_at")) or datetime.now(timezone.utc),
                )
            )

        return {
            "status": "ok",
            "count": len(items),
            "items": [item.model_dump(mode="json") for item in items],
            "preferences": prefs,
        }

    async def get_alert_delivery_log(self, user_id: str, limit: int = 100) -> dict:
        cursor = self.db["decision_alert_delivery_log"].find(
            {"user_id": user_id},
            {"_id": 0},
        ).sort("created_at", -1).limit(limit)
        rows = await cursor.to_list(length=limit)
        return {
            "status": "ok",
            "count": len(rows),
            "items": rows,
        }

    async def auto_resolve_pending_outcomes(
        self,
        user_id: str,
        lookback_hours: int = 72,
        limit: int = 300,
        trigger: str = "manual",
    ) -> dict:
        now = datetime.now(timezone.utc)
        since = now - timedelta(hours=max(1, int(lookback_hours)))
        query = {
            "user_id": user_id,
            "outcome": "pending",
            "created_at": {"$gte": since},
            "recommendation.action": {"$in": ["buy", "sell"]},
        }

        rows = await self.history_repo.find_many(query, sort=[("created_at", -1)], limit=max(1, int(limit)))
        resolved = 0
        skipped = 0
        checked = len(rows)
        skipped_reasons: dict[str, int] = defaultdict(int)
        max_candle_age_minutes = max(1, int(settings.decision_outcome_auto_resolve_max_candle_age_minutes))
        max_candle_age = timedelta(minutes=max_candle_age_minutes)

        candidates: list[dict] = []
        grouped_candidates: dict[tuple[str, str], list[dict]] = defaultdict(list)

        for row in rows:
            rec = row.get("recommendation") or {}
            symbol = str(rec.get("symbol") or "")
            timeframe = str(rec.get("timeframe") or "1h")
            action = str(rec.get("action") or "wait")
            decision_id = str(rec.get("signal_id") or "")
            stop_loss = self._safe_float(rec.get("stop_loss"))
            take_profit = self._safe_float(rec.get("take_profit"))

            if not symbol or action not in {"buy", "sell"}:
                skipped += 1
                skipped_reasons["invalid_signal_context"] += 1
                continue
            if stop_loss is None and take_profit is None:
                skipped += 1
                skipped_reasons["missing_stops"] += 1
                continue

            candidate = {
                "decision_id": decision_id,
                "symbol": symbol,
                "timeframe": timeframe,
                "action": action,
                "stop_loss": stop_loss,
                "take_profit": take_profit,
            }
            candidates.append(candidate)
            grouped_candidates[(symbol, timeframe)].append(candidate)

        latest_candles: dict[tuple[str, str], dict | None] = {}
        if grouped_candidates:
            candle_tasks = [
                self.market_repo.get_latest(symbol=symbol, timeframe=timeframe)
                for (symbol, timeframe) in grouped_candidates.keys()
            ]
            candle_results = await asyncio.gather(*candle_tasks, return_exceptions=True)
            for key, result in zip(grouped_candidates.keys(), candle_results):
                latest_candles[key] = result if not isinstance(result, Exception) else None

        for candidate in candidates:
            symbol = candidate["symbol"]
            timeframe = candidate["timeframe"]
            action = candidate["action"]
            decision_id = candidate["decision_id"]
            stop_loss = candidate["stop_loss"]
            take_profit = candidate["take_profit"]

            candle = latest_candles.get((symbol, timeframe))
            if not candle:
                skipped += 1
                skipped_reasons["market_data_missing"] += 1
                continue

            high, low, close = self._extract_candle_ohlc(candle)
            if close is None:
                skipped += 1
                skipped_reasons["market_data_incomplete"] += 1
                continue

            raw_ts = candle.get("timestamp") if isinstance(candle, dict) else None
            candle_ts: datetime | None = None
            if isinstance(raw_ts, (int, float)):
                try:
                    ts_value = float(raw_ts)
                    if ts_value > 10_000_000_000:
                        ts_value = ts_value / 1000.0
                    candle_ts = datetime.fromtimestamp(ts_value, tz=timezone.utc)
                except Exception:
                    candle_ts = None
            elif isinstance(raw_ts, str) or isinstance(raw_ts, datetime):
                candle_ts = self._to_utc(raw_ts)

            if candle_ts and (now - candle_ts) > max_candle_age:
                skipped += 1
                skipped_reasons["market_data_stale"] += 1
                continue

            outcome = None
            reason = None
            if action == "buy":
                if stop_loss is not None and low is not None and low <= stop_loss:
                    outcome = "loss"
                    reason = "stop_loss_hit"
                elif take_profit is not None and high is not None and high >= take_profit:
                    outcome = "profit"
                    reason = "take_profit_hit"
            elif action == "sell":
                if stop_loss is not None and high is not None and high >= stop_loss:
                    outcome = "loss"
                    reason = "stop_loss_hit"
                elif take_profit is not None and low is not None and low <= take_profit:
                    outcome = "profit"
                    reason = "take_profit_hit"

            if not outcome:
                skipped += 1
                skipped_reasons["target_not_hit"] += 1
                continue

            await self.history_repo.update_outcome(
                signal_id=decision_id,
                user_id=user_id,
                outcome=outcome,
                user_action="accepted",
            )
            await self.db["decision_history"].update_one(
                {
                    "user_id": user_id,
                    "recommendation.signal_id": decision_id,
                },
                {
                    "$set": {
                        "auto_resolution": {
                            "trigger": trigger,
                            "resolved_at": datetime.now(timezone.utc),
                            "reason": reason,
                            "price_context": {
                                "high": high,
                                "low": low,
                                "close": close,
                                "symbol": symbol,
                                "timeframe": timeframe,
                            },
                        }
                    }
                },
            )
            resolved += 1

        run_summary = {
            "type": "auto_outcome_resolution",
            "user_id": user_id,
            "trigger": trigger,
            "checked": checked,
            "resolved": resolved,
            "skipped": skipped,
            "skipped_reasons": dict(skipped_reasons),
            "max_candle_age_minutes": max_candle_age_minutes,
            "lookback_hours": int(lookback_hours),
            "created_at": datetime.now(timezone.utc),
        }
        await self.db["decision_operations_metrics"].insert_one(run_summary)

        if resolved > 0:
            await self._publish_realtime_event(
                user_id=user_id,
                event_type="decision_auto_outcomes_resolved",
                payload={"summary": run_summary},
            )

        return {
            "status": "ok",
            "summary": run_summary,
        }

    async def dispatch_confidence_alerts(
        self,
        user_id: str,
        limit: int = 50,
        trigger: str = "manual",
    ) -> dict:
        result = await self.get_confidence_alerts(user_id=user_id, limit=limit)
        items = result.get("items") or []
        sent = 0
        failed = 0
        skipped = 0
        for item in items:
            for delivery in item.get("delivery") or []:
                status = str(delivery.get("status") or "").lower()
                if status == "sent":
                    sent += 1
                elif status == "failed":
                    failed += 1
                elif status == "skipped":
                    skipped += 1

        run_summary = {
            "type": "alert_dispatch",
            "user_id": user_id,
            "trigger": trigger,
            "alerts": len(items),
            "sent": sent,
            "failed": failed,
            "skipped": skipped,
            "created_at": datetime.now(timezone.utc),
        }
        await self.db["decision_operations_metrics"].insert_one(run_summary)

        await self._publish_realtime_event(
            user_id=user_id,
            event_type="decision_alerts_dispatched",
            payload={"summary": run_summary},
        )

        return {
            "status": "ok",
            "summary": run_summary,
            "count": result.get("count", 0),
            "items": items,
        }

    async def get_operational_metrics(
        self,
        user_id: str,
        hours: int = 24,
        limit: int = 100,
    ) -> dict:
        since = datetime.now(timezone.utc) - timedelta(hours=max(1, int(hours)))
        metrics_cursor = self.db["decision_operations_metrics"].find(
            {
                "user_id": user_id,
                "created_at": {"$gte": since},
            },
            {"_id": 0},
        ).sort("created_at", -1).limit(limit)
        metrics_rows = await metrics_cursor.to_list(length=limit)

        delivery_cursor = self.db["decision_alert_delivery_log"].find(
            {
                "user_id": user_id,
                "created_at": {"$gte": since},
            },
            {"_id": 0, "status": 1, "channel": 1, "attempt_count": 1},
        )
        delivery_rows = await delivery_cursor.to_list(length=5000)

        status_counts: dict[str, int] = defaultdict(int)
        channel_counts: dict[str, int] = defaultdict(int)
        retries_total = 0
        for row in delivery_rows:
            status_counts[str(row.get("status") or "unknown")] += 1
            channel_counts[str(row.get("channel") or "unknown")] += 1
            retries_total += max(0, int(row.get("attempt_count", 0) or 0) - 1)

        total_delivery = len(delivery_rows)
        sent = status_counts.get("sent", 0)
        failed = status_counts.get("failed", 0)
        delivery_success_rate = round((sent / total_delivery), 4) if total_delivery > 0 else 0.0
        delivery_failure_rate = round((failed / total_delivery), 4) if total_delivery > 0 else 0.0

        return {
            "status": "ok",
            "period": {
                "hours": max(1, int(hours)),
                "from": since,
                "to": datetime.now(timezone.utc),
            },
            "summary": {
                "total_delivery_events": total_delivery,
                "delivery_success_rate": delivery_success_rate,
                "delivery_failure_rate": delivery_failure_rate,
                "retry_events": retries_total,
                "status_counts": dict(status_counts),
                "channel_counts": dict(channel_counts),
            },
            "runs": metrics_rows,
        }

    async def refresh_live_calibration_snapshot(
        self,
        user_id: str,
        symbol: str,
        timeframe: str,
        days: int = 30,
        bins: int = 10,
        trigger: str = "event_driven",
    ) -> dict:
        calibration = await self.get_confidence_calibration_report(
            user_id=user_id,
            days=days,
            symbol=symbol,
            timeframe=timeframe,
            bins=bins,
        )
        drift = await self.get_confidence_drift_monitor(
            user_id=user_id,
            days=max(14, days * 2),
            symbol=symbol,
            timeframe=timeframe,
            bins=bins,
        )
        payload = {
            "symbol": symbol,
            "timeframe": timeframe,
            "trigger": trigger,
            "calibration": calibration,
            "drift": drift,
        }
        await self._publish_realtime_event(
            user_id=user_id,
            event_type="decision_calibration_refresh",
            payload=payload,
        )
        return payload

    async def _build_recommendation(
        self,
        user_id: str,
        body: DecisionRecommendRequest,
        prediction_result: dict,
        risk_result: dict,
        strategy_consensus: dict,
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
        reasons = self._build_reasons(prediction_result, risk_result, blended_confidence)

        consensus_direction = str(strategy_consensus.get("consensus_direction", "neutral") or "neutral")
        consensus_strength = float(strategy_consensus.get("consensus_strength", 0.0) or 0.0)
        strategy_confidence_delta = 0.0
        strategy_risk_delta = 0.0
        if consensus_direction in ("long", "short") and consensus_strength > 0:
            aligned = (prediction == "bullish" and consensus_direction == "long") or (
                prediction == "bearish" and consensus_direction == "short"
            )
            if aligned:
                strategy_confidence_delta = min(0.15, consensus_strength * 0.15)
                strategy_risk_delta = -min(10.0, consensus_strength * 10.0)
                reasons.append(
                    "Strategy consensus aligned: "
                    f"direction={consensus_direction}, strength={consensus_strength:.2f}, "
                    f"confidence_delta=+{strategy_confidence_delta:.2f}, risk_delta={strategy_risk_delta:.1f}"
                )
            else:
                strategy_confidence_delta = -min(0.20, consensus_strength * 0.20)
                strategy_risk_delta = min(25.0, consensus_strength * 25.0)
                reasons.append(
                    "Strategy consensus opposed: "
                    f"direction={consensus_direction}, strength={consensus_strength:.2f}, "
                    f"confidence_delta={strategy_confidence_delta:.2f}, risk_delta=+{strategy_risk_delta:.1f}"
                )

        blended_confidence = self._clamp(blended_confidence + strategy_confidence_delta, 0.0, 1.0)
        effective_risk_score = self._clamp(risk_score + strategy_risk_delta, 0.0, 100.0)

        action = self._decide_action(
            prediction,
            blended_confidence,
            threshold=float(adaptive.get("buy_sell_confidence_threshold", self.config.default_buy_sell_confidence_threshold) or self.config.default_buy_sell_confidence_threshold),
            wait_threshold=float(adaptive.get("wait_confidence_threshold", self.config.default_wait_confidence_threshold) or self.config.default_wait_confidence_threshold),
        )

        allocation = risk_result.get("allocation") or {}
        raw_target = allocation.get("target_exposure_pct")
        current_exposure = float(body.current_exposure_pct)

        if raw_target is not None:
            target_exposure = float(raw_target)
        else:
            target_exposure = current_exposure

        if action == "buy":
            position_size_pct = max(0.0, target_exposure - current_exposure)
        elif action == "sell":
            position_size_pct = max(0.0, current_exposure - target_exposure)
        else:
            position_size_pct = 0.0

        # Fallback: if allocation-based sizing gave 0 but risk_result has
        # position_sizing with a valid percentage, use that instead.
        if position_size_pct == 0.0 and action in ("buy", "sell"):
            ps = risk_result.get("position_sizing") or {}
            fallback_pct = float(ps.get("position_pct_of_portfolio", 0.0) or 0.0)
            if fallback_pct > 0.0:
                position_size_pct = fallback_pct

        # Second fallback: if still 0, use a default minimum based on confidence
        if position_size_pct == 0.0 and action in ("buy", "sell"):
            # Use risk_per_trade from body or default to 2%
            risk_per_trade = float(body.risk_per_trade_pct or 2.0)
            # Scale by confidence (min 1% at low confidence, up to risk_per_trade at high confidence)
            min_size = max(1.0, risk_per_trade * blended_confidence)
            position_size_pct = min_size
            reasons.append(f"Size floor applied: {min_size:.2f}% (confidence-based minimum)")

        # Final sanity check: ensure we don't exceed max_exposure_pct
        max_exposure = float(body.max_exposure_pct or 25.0)
        position_size_pct = min(position_size_pct, max_exposure)

        per_action_multiplier = adaptive.get("per_action_multiplier") or {}
        action_multiplier = float(per_action_multiplier.get(action, self.config.default_per_action_multiplier) or self.config.default_per_action_multiplier)
        position_size_pct *= float(adaptive.get("position_size_multiplier", self.config.default_position_size_multiplier) or self.config.default_position_size_multiplier) * action_multiplier

        stop_block = risk_result.get("stop_loss") or {}
        stop_loss = stop_block.get("stop_loss_price")
        take_profit = stop_block.get("take_profit_price")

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
            risk_score=effective_risk_score,
            current_exposure_pct=current_exposure,
            max_exposure_pct=body.max_exposure_pct,
            drawdown_breach=bool((risk_result.get("drawdown") or {}).get("breach", False)),
            position_size_pct=position_size_pct,
        )
        risk_gate.adjusted_fields["strategy_consensus_direction"] = consensus_direction
        risk_gate.adjusted_fields["strategy_consensus_strength"] = round(consensus_strength, 4)
        risk_gate.adjusted_fields["strategy_consensus_net_score"] = float(strategy_consensus.get("net_score", 0.0) or 0.0)
        risk_gate.adjusted_fields["strategy_confidence_delta"] = round(strategy_confidence_delta, 4)
        risk_gate.adjusted_fields["strategy_risk_delta"] = round(strategy_risk_delta, 4)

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

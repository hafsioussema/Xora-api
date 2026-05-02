from app.models.decisions import DecisionExplainabilityStandard


class DecisionExplainabilityMixin:
    """Handles generating clear rationales for AI trading decisions."""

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
        completeness = self._explainability_completeness_check(standard.model_dump(mode="json"))
        if completeness.get("status") != "ok":
            await self.db["ml_quality_alerts"].insert_one(
                {
                    "alert_type": "explainability_incomplete",
                    "timestamp": standard.generated_at,
                    "decision_id": standard.decision_id,
                    "symbol": standard.symbol,
                    "timeframe": standard.timeframe,
                    "details": completeness,
                }
            )

        return {
            "status": "ok",
            "explainability": standard.model_dump(mode="json"),
            "completeness": completeness,
        }

    @staticmethod
    def _explainability_completeness_check(payload: dict) -> dict:
        missing: list[str] = []
        if not payload.get("why_now"):
            missing.append("why_now")
        if not payload.get("why_size"):
            missing.append("why_size")
        if not payload.get("why_risk"):
            missing.append("why_risk")
        why_size = payload.get("why_size") or {}
        why_risk = payload.get("why_risk") or {}
        if isinstance(why_size, dict) and not why_size.get("rationale"):
            missing.append("why_size.rationale")
        if isinstance(why_risk, dict) and "risk_gate_status" not in why_risk:
            missing.append("why_risk.risk_gate_status")
        return {"status": "ok" if not missing else "incomplete", "missing_fields": missing}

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

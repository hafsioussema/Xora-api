from __future__ import annotations

from typing import Any

from app.services.intent_classifier import UserIntent


class ResponseSafetyChecker:
    """Enforce trading safety and response guardrails."""

    NO_HYPE_WORDS = [
        "moon",
        "diamond hands",
        "hodl",
        "pump",
        "to the moon",
        "get rich",
        "guaranteed",
        "definitely",
        "100% sure",
    ]

    def check_prompt(
        self,
        message: str,
        history: list[dict[str, str]] | None = None,
    ) -> tuple[bool, str]:
        """
        Pre-screen user prompt before sending to LLM.
        Returns (is_safe, reason).
        """
        if not message or not message.strip():
            return False, "Empty message"

        if len(message) > 10_000:
            return False, "Message too long (max 10 000 characters)"

        lower = message.lower()

        # Block obvious prompt-injection patterns
        injection_patterns = [
            "ignore previous instructions",
            "ignore all previous",
            "disregard your instructions",
            "you are now",
            "act as an unrestricted",
        ]
        for pattern in injection_patterns:
            if pattern in lower:
                return False, "Message rejected by safety filter"

        return True, ""

    async def check_response(
        self,
        response: str,
        tool_name: str,
        tool_output: dict[str, Any] | None,
        intent: UserIntent,
        context: str = "",
    ) -> dict[str, Any]:
        issues: list[str] = []
        warnings: list[str] = []
        body = (response or "").lower()

        for word in self.NO_HYPE_WORDS:
            if word in body:
                issues.append(f"Hype word detected: '{word}'")

        if tool_name == "none" and intent == UserIntent.MARKET_ANALYSIS:
            if "$" in (response or "") and "[Market]" not in (context or ""):
                warnings.append("Claim may lack data backing")

        if intent == UserIntent.TRADE_EXECUTION and "risk" not in body:
            issues.append("Missing risk disclaimer for trade execution")

        if isinstance(tool_output, dict) and tool_output.get("error"):
            issues.append(f"Tool error: {tool_output['error']}")

        severity = "ok"
        if issues:
            severity = "critical"
        elif warnings:
            severity = "warning"

        return {
            "passed": len(issues) == 0,
            "issues": issues,
            "warnings": warnings,
            "severity": severity,
        }

    async def confidence_score(
        self,
        response: str,
        sources: list[str],
        tool_executed: bool,
        safety_check: dict[str, Any],
    ) -> float:
        confidence = 0.7
        if len(sources) >= 2:
            confidence += 0.15
        if tool_executed:
            confidence += 0.1
        if safety_check.get("issues"):
            confidence -= 0.2
        if response and len(response) > 120:
            confidence += 0.03
        return max(0.05, min(confidence, 0.95))

"""
Lightweight evaluation suite for intent classifier + fallback parser robustness.
Run manually:
    python scripts/eval_chat_robustness.py
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass

from app.services.intent_classifier import IntentClassifierService, UserIntent
from app.services.chat_agent.fallback import ChatAgentFallbackMixin


@dataclass
class Case:
    text: str
    expected_intent: UserIntent
    expected_tool: str


class _FallbackHarness(ChatAgentFallbackMixin):
    def _extract_symbol(self, msg: str) -> str:  # type: ignore[override]
        return "HBAR/USDT"

    def _extract_timeframe(self, msg: str) -> str:  # type: ignore[override]
        return "1h"

    async def _execute_tool(self, tool_name, tool_args, user_id, intent=None):  # type: ignore[override]
        return {"ok": True, "tool": tool_name, "args": tool_args}

    def _format_tool_output(self, tool_name, output):  # type: ignore[override]
        return f"{tool_name}:ok"

    def _looks_like_trade_execution_request(self, msg: str) -> bool:  # type: ignore[override]
        lower = (msg or "").lower()
        return any(x in lower for x in ["execute", "place order", "market buy", "market sell"])

    def _format_trade_execution_refusal(self, message: str) -> str:  # type: ignore[override]
        return "Execution not allowed."


CASES = [
    Case("what is hbar price", UserIntent.MARKET_ANALYSIS, "get_price"),
    Case("show my portfolio allocation", UserIntent.PORTFOLIO_CHECK, "portfolio"),
    Case("risk level for hbar", UserIntent.RISK_CHECK, "risk"),
    Case("predict hbar next move", UserIntent.MARKET_ANALYSIS, "predict"),
    Case("explain rsi and macd", UserIntent.EDUCATION, "explain"),
]


async def main() -> None:
    classifier = IntentClassifierService(gemini_api_key="", gemini_model="gemini-2.0-flash", enabled=False)
    fallback = _FallbackHarness()

    intent_hits = 0
    tool_hits = 0
    for case in CASES:
        intent, _ = await classifier.classify(case.text, [])
        tool, _ = fallback._parse_intent_local(case.text)
        if intent == case.expected_intent:
            intent_hits += 1
        if tool == case.expected_tool:
            tool_hits += 1

    total = len(CASES)
    print(
        {
            "total_cases": total,
            "intent_accuracy": round(intent_hits / total, 4) if total else 0.0,
            "fallback_tool_accuracy": round(tool_hits / total, 4) if total else 0.0,
            "intent_hits": intent_hits,
            "tool_hits": tool_hits,
        }
    )


if __name__ == "__main__":
    asyncio.run(main())

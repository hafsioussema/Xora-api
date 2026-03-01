"""
Deterministic Responder — Instant responses without LLM.

Handles intents that don't need natural language generation:
- Greetings → template response
- Price/buy/sell/portfolio/risk → tool execution + formatted template

This bypasses Ollama entirely for ~70% of queries, reducing response
time from 30-60s to <1s.
"""
from __future__ import annotations

import logging
import re
from datetime import datetime, timezone
from typing import Any, Dict, Tuple

from app.services.intent_classifier import UserIntent

logger = logging.getLogger(__name__)

# Intents that can be handled without LLM
DETERMINISTIC_INTENTS = {
    UserIntent.SMALL_TALK,
    UserIntent.TRADE_EXECUTION,
    UserIntent.PORTFOLIO_CHECK,
    UserIntent.RISK_CHECK,
}

# Greeting patterns
GREETING_TOKENS = {"hi", "hello", "hey", "yo", "bonjour", "salut", "sup", "hola"}

# Intent-to-tool mapping for deterministic routing
INTENT_TOOL_MAP: Dict[UserIntent, str | None] = {
    UserIntent.SMALL_TALK: None,  # No tool needed
    UserIntent.TRADE_EXECUTION: None,  # Resolved by keyword below
    UserIntent.PORTFOLIO_CHECK: "portfolio",
    UserIntent.RISK_CHECK: "risk",
}


class DeterministicResponder:
    """
    Routes deterministic queries directly to tool execution,
    bypassing the LLM entirely.
    """

    @staticmethod
    def can_handle(intent: UserIntent, message: str) -> bool:
        """Check if this intent can be handled without LLM."""
        if intent == UserIntent.SMALL_TALK:
            return DeterministicResponder._is_simple_greeting(message)
        return intent in DETERMINISTIC_INTENTS

    @staticmethod
    def _is_simple_greeting(message: str) -> bool:
        normalized = re.sub(r"[^a-z0-9 ]+", " ", (message or "").lower())
        tokens = [t for t in normalized.split() if t]
        if not tokens:
            return False
        return all(t in GREETING_TOKENS for t in tokens)

    @staticmethod
    def resolve_tool(intent: UserIntent, message: str) -> Tuple[str, Dict[str, Any]]:
        """
        Resolve the tool name and args from intent + message keywords.
        Returns ("none", {}) for greetings.
        """
        msg = (message or "").lower().strip()

        if intent == UserIntent.SMALL_TALK:
            return "none", {}

        # Trade execution — detect buy/sell from keywords
        if intent == UserIntent.TRADE_EXECUTION:
            symbol = _extract_symbol(msg)
            if any(w in msg for w in ["buy", "purchase", "long"]):
                amount = _extract_amount(msg)
                return "buy", {"symbol": symbol, "amount": amount}
            if any(w in msg for w in ["sell", "dump", "short"]):
                amount = _extract_amount(msg)
                return "sell", {"symbol": symbol, "amount": amount}
            # Fallback — get price first
            return "get_price", {"symbol": symbol}

        # Portfolio check
        if intent == UserIntent.PORTFOLIO_CHECK:
            return "portfolio", {}

        # Risk check
        if intent == UserIntent.RISK_CHECK:
            symbol = _extract_symbol(msg)
            timeframe = _extract_timeframe(msg)
            return "risk", {"symbol": symbol, "timeframe": timeframe}

        # Price queries (detected by keywords)
        if any(w in msg for w in ["price", "cost", "quote", "worth", "how much"]):
            symbol = _extract_symbol(msg)
            return "get_price", {"symbol": symbol}

        return "none", {}

    @staticmethod
    def format_greeting() -> Dict[str, Any]:
        """Return an instant greeting response."""
        return {
            "response": "👋 Hey! I'm MarketMind, your HBAR trading assistant. Ask me about prices, predictions, or risk! 🚀",
            "tool": "none",
            "tool_output": None,
            "thought": "Deterministic greeting",
            "engine": "deterministic",
            "confidence": 0.95,
            "sources": ["greeting_template"],
            "source_details": [
                {
                    "type": "greeting",
                    "content": "Template greeting response",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            ],
            "has_data": False,
        }

    @staticmethod
    def format_tool_response(
        tool_name: str,
        tool_output: Any,
        sources: list[str] | None = None,
    ) -> Dict[str, Any]:
        """Format a deterministic response from tool execution."""
        if tool_output and isinstance(tool_output, dict) and tool_output.get("error"):
            response_text = f"⚠️ {tool_output['error']}"
            if tool_output.get("suggestion"):
                response_text += f"\n💡 {tool_output['suggestion']}"
        else:
            response_text = _format_tool_output(tool_name, tool_output)

        result_sources = sources or []
        if tool_name != "none":
            result_sources.append(f"tool_{tool_name}")

        return {
            "response": response_text,
            "tool": tool_name,
            "tool_output": tool_output,
            "thought": f"Deterministic ({tool_name})",
            "engine": "deterministic",
            "confidence": 0.9,
            "sources": result_sources,
            "source_details": [
                {
                    "type": "tool_call",
                    "content": f"{tool_name} executed (deterministic)",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                    "tool": tool_name,
                }
            ],
            "has_data": True,
        }


# ── Helpers (extracted from ChatAgentService for reuse) ────

def _extract_symbol(msg: str) -> str:
    match = re.search(r"\b([a-zA-Z]{3,5})\b", msg.upper())
    if match and match.group(1) not in {"BUY", "SELL", "WHAT", "HOW", "PRICE", "SHOW", "LONG", "SHORT", "DUMP", "RISK", "SAFE"}:
        return f"{match.group(1)}/USDT"
    return "HBAR/USDT"


def _extract_timeframe(msg: str) -> str:
    if "4h" in msg:
        return "4h"
    if "1d" in msg or "daily" in msg:
        return "1d"
    return "1h"


def _extract_amount(msg: str) -> float:
    match = re.search(r"\b(\d+(?:\.\d+)?)\b", msg)
    return float(match.group(1)) if match else 0.0


def _format_tool_output(tool_name: str, output: dict) -> str:
    """Format tool output into user-friendly text."""
    if not output:
        return "✅ Done."

    if tool_name == "get_price":
        return f"💰 **{output.get('symbol')}**: ${output.get('price', 0):,.6f}"

    if tool_name in ["buy", "sell"]:
        action = "Bought" if tool_name == "buy" else "Sold"
        emoji = "🟢" if tool_name == "buy" else "🔴"
        return (
            f"{emoji} **{action}** {output.get('amount')} {output.get('symbol')}\n"
            f"Price: ${output.get('price', 0):,.6f}\n"
            f"Total: ${output.get('total_cost', output.get('total_received', 0)):,.2f}"
        )

    if tool_name == "portfolio":
        bal = output.get("usdt_balance", 0)
        total = output.get("total_value", 0)
        base = f"👛 **Portfolio**\nTotal Value: **${total:,.2f}**\nUSDT: ${bal:,.2f}"
        pos = output.get("positions", {})
        if pos:
            base += "\n\n**Positions:**"
            for s, d in pos.items():
                if d.get("amount", 0) > 0:
                    base += f"\n• {s}: {d['amount']:.2f} (${d['current_value']:.2f})"
        return base

    if tool_name == "predict":
        pred = output.get("prediction", "neutral").upper()
        conf = output.get("confidence", 0) * 100
        emoji = "📈" if pred == "BULLISH" else "📉" if pred == "BEARISH" else "➡️"
        return f"{emoji} **Prediction: {pred}**\nConfidence: {conf:.1f}%"

    if tool_name == "risk":
        score = output.get("risk_score", 0)
        level = output.get("risk_level", "unknown").upper()
        return f"🛡️ **Risk Level: {level}** (Score: {score:.1f}/100)"

    if tool_name == "explain":
        narrative = output.get("narrative", "No explanation available.")
        return f"📊 **Market Analysis**\n\n{narrative}"

    return "✅ Command completed."

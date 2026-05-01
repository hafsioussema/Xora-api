"""
Deterministic Responder — Instant responses without LLM.

Handles intents that don't need natural language generation:
- Greetings → template response
- Price/buy/sell/portfolio/risk → tool execution + formatted template

This bypasses the Gemini API entirely for ~70% of queries, reducing response
time from 30-60s to <1s.
"""
from __future__ import annotations

import structlog
import re
from datetime import datetime, timezone
from typing import Any, Dict, Tuple

from app.config import settings
from app.services.function_calling import SUPPORTED_SYMBOLS, SUPPORTED_TIMEFRAMES
from app.services.intent_classifier import UserIntent

logger = structlog.get_logger(__name__)

# Intents that can be handled without LLM
DETERMINISTIC_INTENTS = {
    UserIntent.SMALL_TALK,
    UserIntent.TRADE_EXECUTION,
    UserIntent.PORTFOLIO_CHECK,
    UserIntent.RISK_CHECK,
    UserIntent.MARKET_ANALYSIS,
}

# Greeting patterns
GREETING_TOKENS = {"hi", "hello", "hey", "yo", "bonjour", "salut", "sup", "hola"}
FRENCH_GREETING_TOKENS = {"bonjour", "salut", "coucou", "bonsoir"}
SYMBOL_ALIASES = {
    "BITCOIN": "BTC",
    "ETHEREUM": "ETH",
    "SOLANA": "SOL",
    "RIPPLE": "XRP",
    "HEDERA": "HBAR",
}

SUPPORTED_SYMBOL_SET = {s.upper() for s in SUPPORTED_SYMBOLS}
SUPPORTED_BASE_ASSETS = {s.split("/")[0] for s in SUPPORTED_SYMBOL_SET}
DEFAULT_SYMBOL = "HBAR/USDT" if "HBAR/USDT" in SUPPORTED_SYMBOL_SET else next(iter(SUPPORTED_SYMBOL_SET), "HBAR/USDT")
SUPPORTED_TF_SET = {t.lower() for t in SUPPORTED_TIMEFRAMES}
DEFAULT_TIMEFRAME = "1h" if "1h" in SUPPORTED_TF_SET else next(iter(SUPPORTED_TF_SET), "1h")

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
        if intent == UserIntent.TRADE_EXECUTION:
            return _looks_like_explicit_trade_command(message)
        if intent == UserIntent.MARKET_ANALYSIS:
            msg = (message or "").lower()
            if _is_overview_synthesis_request(msg):
                return False
            return any(
                w in msg
                for w in [
                    "price", "quote", "predict", "forecast", "trend", "analysis",
                    "risk", "volatility", "support", "resistance",
                ]
            )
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
            if _is_non_execution_trade_context(msg):
                return "none", {}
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

        if intent == UserIntent.MARKET_ANALYSIS:
            symbol = _extract_symbol(msg)
            timeframe = _extract_timeframe(msg)
            if any(w in msg for w in ["predict", "forecast", "projection", "signal", "next move"]):
                return "predict", {"symbol": symbol, "timeframe": timeframe}
            if any(w in msg for w in ["risk", "volatile", "volatility", "drawdown", "safe", "leverage", "stop loss", "position size"]):
                return "risk", {"symbol": symbol, "timeframe": timeframe}
            if any(w in msg for w in ["analysis", "trend", "support", "resistance", "momentum", "why"]):
                return "explain", {"symbol": symbol, "timeframe": timeframe}
            if any(w in msg for w in ["price", "quote", "worth", "how much"]):
                return "get_price", {"symbol": symbol}

        # Price queries (detected by keywords)
        if any(w in msg for w in ["price", "cost", "quote", "worth", "how much"]):
            symbol = _extract_symbol(msg)
            return "get_price", {"symbol": symbol}

        return "none", {}

    @staticmethod
    def format_greeting(message: str = "") -> Dict[str, Any]:
        """Return an instant greeting response."""
        language = _detect_language(message)
        assistant_name = settings.trading_assistant_name
        if language == "fr":
            greeting = (
                f"Bonjour ! Je suis {assistant_name}, votre assistant de trading. "
                "Je peux vous aider avec les prix, les prédictions et le risque."
            )
        else:
            greeting = (
                f"Hello! I am {assistant_name}, your trading assistant. "
                "I can help with prices, predictions, and risk."
            )

        return {
            "response": greeting,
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
            response_text = f" {tool_output['error']}"
            if tool_output.get("suggestion"):
                response_text += f"\n {tool_output['suggestion']}"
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


def _detect_language(message: str) -> str:
    normalized = re.sub(r"[^a-z0-9àâçéèêëîïôûùüÿñæœ ]+", " ", (message or "").lower())
    tokens = [t for t in normalized.split() if t]
    if any(token in FRENCH_GREETING_TOKENS for token in tokens):
        return "fr"
    if any(ch in normalized for ch in ["é", "è", "à", "ù", "ç"]):
        return "fr"
    return "en"


# ── Helpers (extracted from ChatAgentService for reuse) ────

def _extract_symbol(msg: str) -> str:
    upper_msg = (msg or "").upper()
    pair_match = re.search(r"\b([A-Z0-9]{2,10}/[A-Z0-9]{2,10})\b", upper_msg)
    if pair_match:
        pair = pair_match.group(1)
        if pair in SUPPORTED_SYMBOL_SET:
            return pair

    normalized = re.sub(r"[^A-Z0-9 ]+", " ", upper_msg)
    for alias, ticker in SYMBOL_ALIASES.items():
        normalized = normalized.replace(alias, ticker)

    tokens = [t for t in normalized.split() if t]
    blocked = {
        "BUY", "SELL", "WHAT", "HOW", "PRICE", "SHOW", "LONG", "SHORT", "DUMP",
        "RISK", "SAFE", "PREDICT", "FORECAST", "ANALYSIS", "TREND", "PORTFOLIO",
    }
    for token in tokens:
        if token in blocked:
            continue
        if token in SUPPORTED_BASE_ASSETS:
            candidate = f"{token}/USDT"
            if candidate in SUPPORTED_SYMBOL_SET:
                return candidate
    return DEFAULT_SYMBOL


def _extract_timeframe(msg: str) -> str:
    normalized = (msg or "").lower()
    if any(k in normalized for k in ["4h", "240m", "4 hour", "4-hour"]):
        return "4h" if "4h" in SUPPORTED_TF_SET else DEFAULT_TIMEFRAME
    if any(k in normalized for k in ["1d", "daily", "24h", "1 day", "day"]):
        return "1d" if "1d" in SUPPORTED_TF_SET else DEFAULT_TIMEFRAME
    return "1h" if "1h" in SUPPORTED_TF_SET else DEFAULT_TIMEFRAME


def _extract_amount(msg: str) -> float:
    match = re.search(r"\b(\d+(?:\.\d+)?)\b", msg)
    return float(match.group(1)) if match else 0.0


def _format_tool_output(tool_name: str, output: dict) -> str:
    """Format tool output into user-friendly text."""
    if not output:
        return " Done."

    if tool_name == "get_price":
        return f" **{output.get('symbol')}**: ${output.get('price', 0):,.6f}"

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
        base = f" **Portfolio**\nTotal Value: **${total:,.2f}**\nUSDT: ${bal:,.2f}"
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
        emoji = "" if pred == "BULLISH" else "" if pred == "BEARISH" else ""
        return f"{emoji} **Prediction: {pred}**\nConfidence: {conf:.1f}%"

    if tool_name == "risk":
        score = output.get("risk_score", 0)
        level = output.get("risk_level", "unknown").upper()
        return f" **Risk Level: {level}** (Score: {score:.1f}/100)"

    if tool_name == "explain":
        return _format_explain_output(output)

    return " Command completed."


def _format_explain_output(output: dict) -> str:
    """Build a human-readable narrative from ExplanationOrchestrator output."""
    narrative = output.get("narrative")
    if narrative:
        return f" **Market Analysis**\n\n{narrative}"

    symbol = output.get("symbol", "Unknown")
    prediction = output.get("prediction", "")
    confidence = output.get("confidence", 0)
    features = output.get("feature_importances") or output.get("features") or []
    status = output.get("status", "")

    if status == "no_prediction":
        return f" **Market Analysis** — {symbol}\n\nNo prediction data available yet. Run a prediction first."
    if status == "error":
        return f" **Market Analysis** — {symbol}\n\n {output.get('message', 'Explanation service error.')}"

    lines = [f" **Market Analysis** — {symbol}"]

    if prediction:
        emoji = "" if prediction.lower() == "bullish" else "" if prediction.lower() == "bearish" else ""
        conf_pct = confidence * 100 if isinstance(confidence, float) and confidence <= 1 else confidence
        lines.append(f"\n{emoji} **Direction: {prediction.upper()}** (Confidence: {conf_pct:.1f}%)")

    if features and isinstance(features, list):
        lines.append("\n**Key Drivers:**")
        for i, feat in enumerate(features[:6]):
            name = feat.get("feature") or feat.get("name", f"Feature {i+1}")
            importance = feat.get("importance", feat.get("weight", 0))
            direction = feat.get("direction", "")
            arrow = "↑" if direction == "positive" else "↓" if direction == "negative" else "•"
            lines.append(f"  {arrow} **{name}**: {abs(importance):.4f}")

    if not prediction and not features:
        lines.append("\nNo detailed explanation data available.")

    return "\n".join(lines)


def _is_non_execution_trade_context(message: str) -> bool:
    msg = (message or "").lower()
    non_exec_markers = [
        "educational question",
        "not a buy/sell signal",
        "not buy",
        "not sell",
        "no buy/sell",
        "beginner-friendly",
        "step by step",
        "step-by-step",
        "checklist",
        "overfitting",
        "look-ahead bias",
        "look ahead bias",
        "before going live",
    ]
    return any(marker in msg for marker in non_exec_markers)


def _looks_like_explicit_trade_command(message: str) -> bool:
    msg = (message or "").lower().strip()
    if not msg or _is_non_execution_trade_context(msg):
        return False

    has_trade_word = any(w in msg for w in ["buy", "sell", "long", "short", "purchase", "dump"])
    if not has_trade_word:
        return False

    return (
        bool(re.match(r"^(please\s+)?(buy|sell|long|short|purchase)\b", msg))
        or any(p in msg for p in ["place order", "execute", "open position", "close position", "market buy", "market sell"])
    )


def _is_overview_synthesis_request(message: str) -> bool:
    msg = (message or "").lower()
    overview_phrases = [
        "market overview",
        "clear market overview",
        "big picture",
        "overall view",
        "summarize",
        "summary",
        "synthesize",
        "educational question",
    ]
    if any(p in msg for p in overview_phrases):
        return True

    has_context_signals = sum(
        1 for marker in ["price", "prediction", "confidence", "risk", "score"] if marker in msg
    )
    return has_context_signals >= 3 and ("overview" in msg or "explain" in msg)

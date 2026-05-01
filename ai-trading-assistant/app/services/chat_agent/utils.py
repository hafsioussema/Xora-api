import re
import json
from datetime import datetime, timezone
from typing import Any, Tuple, Dict

from app.services.function_calling import SUPPORTED_SYMBOLS, SUPPORTED_TIMEFRAMES

SUPPORTED_SYMBOL_SET = {s.upper() for s in SUPPORTED_SYMBOLS}
SUPPORTED_BASE_ASSETS = {s.split("/")[0] for s in SUPPORTED_SYMBOL_SET}
DEFAULT_SYMBOL = "HBAR/USDT" if "HBAR/USDT" in SUPPORTED_SYMBOL_SET else next(iter(SUPPORTED_SYMBOL_SET), "HBAR/USDT")
SUPPORTED_TIMEFRAME_SET = {t.lower() for t in SUPPORTED_TIMEFRAMES}
DEFAULT_TIMEFRAME = "1h" if "1h" in SUPPORTED_TIMEFRAME_SET else next(iter(SUPPORTED_TIMEFRAME_SET), "1h")
INTENT_CONFIDENCE_THRESHOLD = 0.40
INTENT_LOW_CONFIDENCE_THRESHOLD = 0.45
SYMBOL_ALIASES = {
    "bitcoin": "BTC",
    "ethereum": "ETH",
    "solana": "SOL",
    "ripple": "XRP",
    "hedera": "HBAR",
    "binance coin": "BNB",
    "dogecoin": "DOGE",
    "cardano": "ADA",
}

IMPROVED_SYSTEM = """You are MarketMind, a trading assistant focused on crypto markets and strategy education.
Always answer trading-related questions (market structure, indicators, risk, portfolio, entries/exits, psychology, and execution planning).
You do not execute trades or place buy/sell orders. If the user asks you to buy or sell, explain the setup, risk, and what to watch instead.
When live data is needed, call a tool on line 1 using TOOL:{"tool":"name","args":{...}}.
If no tool is needed, answer directly in concise, practical language.
Available tools: get_price, portfolio, predict, risk, explain
IMPORTANT — Symbol handling:
- If the user specifies a symbol (e.g. "BTC", "ETH", "HBAR"), use it.
- If the user asks for a prediction, price, or analysis WITHOUT specifying a symbol, DO NOT guess or default. Instead, ask the user to clarify which asset they mean (e.g. "Which asset are you interested in? I support BTC, ETH, HBAR, SOL, and more.").
"""


class ChatAgentUtilsMixin:
    """Contains pure static helper functions and constants for the Chat Agent."""

    @staticmethod
    def _coerce_timestamp(value: Any) -> datetime:
        if isinstance(value, datetime):
            return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
        if isinstance(value, str) and value.strip():
            try:
                parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
                return parsed if parsed.tzinfo is not None else parsed.replace(tzinfo=timezone.utc)
            except ValueError:
                pass
        return datetime.now(timezone.utc)

    @staticmethod
    def _sanitize_preview(content: str) -> str:
        return (content or "").strip().replace("\n", " ")[:100]

    @staticmethod
    def _sanitize_user_context_text(text: str) -> str:
        cleaned = (text or "").replace("[", "(").replace("]", ")")
        return re.sub(r"\s+", " ", cleaned).strip()

    @staticmethod
    def _try_parse_tool_json_line(line: str) -> Tuple[str, Dict] | None:
        line = (line or "").strip()
        if not (line.startswith("{") and line.endswith("}")):
            return None
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            return None

        tool_name = obj.get("tool")
        args = obj.get("args", {})
        if isinstance(tool_name, str) and isinstance(args, dict):
            return tool_name, args
        return None

    @classmethod
    def _sanitize_response_text(cls, text: str) -> str:
        if not text:
            return text
        lines = text.strip().splitlines()
        if not lines:
            return text

        first = lines[0].strip()
        if first.startswith("TOOL:"):
            lines = lines[1:]
        else:
            parsed = cls._try_parse_tool_json_line(first)
            if parsed:
                lines = lines[1:]

        cleaned = "\n".join(lines).strip()
        parsed_block = cls._extract_leading_tool_json_block(cleaned)
        if parsed_block:
            _, _, cleaned = parsed_block
        return cleaned.strip()

    @staticmethod
    def _extract_leading_tool_json_block(text: str) -> Tuple[str, Dict, str] | None:
        if not text:
            return None
        stripped = text.lstrip()
        if not stripped.startswith("{"):
            return None
        try:
            obj, end_idx = json.JSONDecoder().raw_decode(stripped)
        except json.JSONDecodeError:
            return None

        if not isinstance(obj, dict):
            return None
        tool_name = obj.get("tool")
        args = obj.get("args", {})
        if not isinstance(tool_name, str) or not isinstance(args, dict):
            return None

        remainder = stripped[end_idx:].lstrip()
        return tool_name, args, remainder

    @staticmethod
    def _is_greeting_only(message: str) -> bool:
        normalized = re.sub(r"[^a-zA-Z ]+", " ", (message or "").lower()).strip()
        return normalized in {"hi", "hello", "hey", "yo", "salut", "bonjour", "bonsoir"}

    @classmethod
    def _calculate_confidence(
        cls,
        message: str,
        tool_name: str,
        response: str,
        tool_output: Any,
        sources: list[str],
    ) -> float:
        confidence = 0.6
        if tool_name != "none" and isinstance(tool_output, dict) and not tool_output.get("error"):
            confidence += 0.2
        if len(sources) >= 2:
            confidence += 0.15
        if "rag_history" in sources:
            confidence += 0.05
        if response and len(response) > 100:
            confidence += 0.05
        if cls._is_greeting_only(message):
            confidence = max(confidence, 0.8)
        return min(confidence, 0.95)

    @staticmethod
    def _should_create_summary(session: dict) -> bool:
        if not isinstance(session, dict):
            return False
        message_count = session.get("message_count")
        if isinstance(message_count, int):
            if message_count <= 0:
                return False
            return message_count % 12 == 0
        messages = session.get("messages", [])
        if not messages:
            return False
        return len(messages) % 12 == 0

    @staticmethod
    def _generate_session_summary(session: dict) -> tuple[str, list[str]]:
        messages = session.get("messages", []) if isinstance(session, dict) else []
        intent_history = session.get("intent_history", []) if isinstance(session, dict) else []
        user_messages = [m.get("content", "") for m in messages if m.get("role") == "user"]
        assistant_messages = [m.get("content", "") for m in messages if m.get("role") == "assistant"]
        recent_user = " | ".join(user_messages[-3:])[:400]
        top_intents = list(dict.fromkeys(intent_history[-8:]))
        summary = (
            "User focus summary: "
            f"recent_questions={recent_user or 'n/a'}; "
            f"primary_intents={', '.join(top_intents) if top_intents else 'market_analysis'}; "
            f"assistant_turns={len(assistant_messages)}."
        )
        topics = top_intents[:5] if top_intents else ["market_analysis"]
        return summary, topics

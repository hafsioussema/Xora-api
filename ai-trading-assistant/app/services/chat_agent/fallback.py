import structlog
from typing import Dict, Any, Tuple
from datetime import datetime, timezone

from app.services.intent_classifier import UserIntent


logger = structlog.get_logger(__name__)


class ChatAgentFallbackMixin:
    """Provides keyword-based fallback answers when LLM is unavailable."""

    async def _process_locally(
        self,
        message: str,
        user_id: str,
        notice: str | None = None,
        intent: UserIntent | None = None,
    ) -> Dict[str, Any]:
        """Keyword-based intent parsing when LLM fails."""
        guard = getattr(self, "compliance_guard", None)
        safe_message = guard.scrub_text(message) if guard is not None else message
        logger.info(" Using Local Fallback for: %s", safe_message)
        
        tool_name, tool_args = self._parse_intent_local(message)
        tool_output = None
        
        if tool_name != "none":
            tool_output = await self._execute_tool(tool_name, tool_args, user_id, intent=intent)
            
        response_text = self._format_response_local(message, tool_name, tool_output)
        if notice:
            response_text = f"{notice}\n\n{response_text}"
        
        return {
            "response": response_text,
            "tool": tool_name,
            "tool_output": tool_output,
            "thought": "Local Fallback (Gemini unavailable)",
            "engine": "fallback",
            "fallback_state": {
                "active": True,
                "reason": "gemini_unavailable_or_failed",
                "parser": "deterministic_keyword",
            },
            "confidence": 0.45,
            "sources": ["fallback_parser"],
            "source_details": [
                {
                    "type": "fallback",
                    "content": "Local keyword parser response",
                    "timestamp": datetime.now(timezone.utc).isoformat(),
                }
            ],
            "has_data": bool(tool_output),
        }

    def _parse_intent_local(self, message: str) -> Tuple[str, Dict]:
        msg = message.lower().strip()
        symbol = self._extract_symbol(msg)
        timeframe = self._extract_timeframe(msg)

        educational_markers = [
            "educational question",
            "not a buy/sell signal",
            "not buy",
            "not sell",
            "beginner-friendly",
            "step by step",
            "step-by-step",
            "checklist",
            "overfitting",
            "look-ahead bias",
            "before going live",
            "backtesting",
            "how it works",
        ]
        if any(marker in msg for marker in educational_markers):
            return "explain", {"symbol": symbol, "timeframe": timeframe}

        if any(w in msg for w in ["price", "cost", "quote", "worth", "spot", "last price"]):
            return "get_price", {"symbol": symbol}
        
        if any(w in msg for w in ["buy", "purchase", "long", "entry", "open position"]):
            if self._looks_like_trade_execution_request(msg):
                return "none", {}
            return "explain", {"symbol": symbol, "timeframe": timeframe}
            
        if any(w in msg for w in ["sell", "dump", "short", "exit", "close position", "take profit"]):
            if self._looks_like_trade_execution_request(msg):
                return "none", {}
            return "explain", {"symbol": symbol, "timeframe": timeframe}
            
        if any(w in msg for w in ["portfolio", "holdings", "wallet", "balance", "allocation", "exposure"]):
            return "portfolio", {}
            
        if any(w in msg for w in ["predict", "forecast", "direction", "signal", "next move", "probability"]):
            return "predict", {"symbol": symbol, "timeframe": timeframe}
            
        if any(w in msg for w in ["risk", "safe", "danger", "drawdown", "stop loss", "position size", "volatility", "leverage"]):
            return "risk", {"symbol": symbol, "timeframe": timeframe}

        if any(w in msg for w in ["explain", "analysis", "why", "trend", "support", "resistance", "rsi", "macd", "ema", "bollinger", "strategy"]):
            return "explain", {"symbol": symbol, "timeframe": timeframe}

        return "none", {}

    def _format_response_local(self, message: str, tool_name: str, output: Any) -> str:
        """Templates for local response."""
        if tool_name == "none":
            if self._looks_like_trade_execution_request(message):
                return self._format_trade_execution_refusal(message)
            return (
                " **Local Trading Mode**\n"
                "I can still answer core trading requests using local tools.\n\n"
                "Try:\n"
                "• \"Price SOL\"\n"
                "• \"Predict BTC 4h\"\n"
                "• \"Risk for ETH 1d\"\n"
                "• \"Explain HBAR trend\"\n"
                "• \"Show portfolio allocation\"\n\n"
                " Tip: set GEMINI_API_KEY for richer conversational answers."
            )
        
        if output and output.get("error"):
            return f" Error: {output['error']}"

        return self._format_tool_output(tool_name, output)

import json
import logging
import re
from enum import Enum
from typing import Any, Dict, List, Tuple

import httpx


logger = logging.getLogger(__name__)

GEMINI_API_BASE = "https://generativelanguage.googleapis.com/v1beta"


class UserIntent(str, Enum):
    SMALL_TALK = "small_talk"
    MARKET_ANALYSIS = "market_analysis"
    TRADE_EXECUTION = "trade_execution"
    EDUCATION = "education"
    PORTFOLIO_CHECK = "portfolio_check"
    RISK_CHECK = "risk_check"
    CLARIFICATION = "clarification"
    STRATEGY_BUILDER = "strategy_builder"


class IntentClassifierService:
    def __init__(self, gemini_api_key: str, gemini_model: str, enabled: bool = True, use_llm_classify: bool = False):
        self.gemini_api_key = gemini_api_key
        self.gemini_model = gemini_model
        self.enabled = enabled
        self.use_llm_classify = use_llm_classify

    async def classify(self, message: str, history: List[dict]) -> Tuple[UserIntent, Dict[str, Any]]:
        if not self.enabled or not self.use_llm_classify:
            return self._fallback_classify(message)

        system = """You are an intent classifier for a trading assistant.
Classify the user's intent into one of:
small_talk, market_analysis, trade_execution, education, portfolio_check, risk_check, clarification, strategy_builder

Output JSON only:
{"intent":"market_analysis","confidence":0.9,"parameters":{"symbol":"HBAR/USDT","action":"","amount":0}}
"""
        context_lines = [f"{m.get('role', 'user')}: {m.get('content', '')}" for m in (history or [])[-3:]]
        context_lines.append(f"user: {message}")
        context = "\n".join(context_lines)

        try:
            response = await self._call_gemini(system, context)
            data = json.loads((response or "").strip())
            intent_raw = str(data.get("intent", UserIntent.SMALL_TALK.value))
            intent = UserIntent(intent_raw) if intent_raw in {i.value for i in UserIntent} else UserIntent.SMALL_TALK
            parameters = data.get("parameters", {}) if isinstance(data.get("parameters", {}), dict) else {}
            if "confidence" in data:
                parameters["confidence"] = data["confidence"]
            return intent, parameters
        except Exception as exc:
            logger.warning("Intent classifier fallback (%s)", exc)
            return self._fallback_classify(message)

    async def _call_gemini(self, system: str, context: str) -> str:
        url = f"{GEMINI_API_BASE}/models/{self.gemini_model}:generateContent?key={self.gemini_api_key}"
        payload = {
            "system_instruction": {
                "parts": [{"text": system}]
            },
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": context}],
                }
            ],
            "generationConfig": {
                "temperature": 0.0,
                "maxOutputTokens": 200,
            },
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(url, json=payload)
            resp.raise_for_status()
            body = resp.json()
            candidates = body.get("candidates", [])
            if not candidates:
                return ""
            parts = candidates[0].get("content", {}).get("parts", [])
            return "".join(p.get("text", "") for p in parts)

    def _fallback_classify(self, message: str) -> Tuple[UserIntent, Dict[str, Any]]:
        msg = (message or "").lower()
        normalized = re.sub(r"[^a-z0-9 ]+", " ", msg)
        tokens = [t for t in normalized.split() if t]
        greeting_tokens = {"hi", "hello", "hey", "bonjour", "salut"}
        if tokens and all(t in greeting_tokens for t in tokens):
            return UserIntent.SMALL_TALK, {"confidence": 1.0}

        educational_keywords = {
            "explain", "backtesting", "backtest", "strategy", "beginner", "step", "checklist",
            "pitfall", "pitfalls", "overfitting", "bias", "look", "ahead", "how", "what",
        }
        educational_phrases = [
            "what is", "how does", "how do", "step by step", "step-by-step",
            "educational question", "not a buy/sell signal", "not buy", "not sell",
            "look-ahead bias", "go live", "before going live",
        ]
        if any(k in tokens for k in educational_keywords) or any(p in msg for p in educational_phrases):
            return UserIntent.EDUCATION, {"confidence": 0.8}

        strategy_keywords = {"create", "build", "strategy", "simulate", "test", "rules", "rule", "condition"}
        strategy_phrases = ["create strategy", "build strategy", "new strategy", "make a strategy", "test a strategy", "if price", "when rsi", "when macd", "buy when", "sell when"]
        if (any(k in tokens for k in strategy_keywords) and len(tokens) > 3) or any(p in msg for p in strategy_phrases):
            return UserIntent.STRATEGY_BUILDER, {"confidence": 0.75}

        has_trade_words = any(x in tokens for x in ["buy", "sell", "long", "short", "entry", "exit", "tp"])
        has_trade_command_cue = (
            bool(re.match(r"^\s*(please\s+)?(buy|sell|long|short)\b", msg))
            or any(p in msg for p in ["place order", "execute", "market buy", "market sell", "open position", "close position"])
        )
        if has_trade_words and has_trade_command_cue:
            return UserIntent.TRADE_EXECUTION, {"confidence": 0.8}
        if any(x in tokens for x in ["portfolio", "wallet", "balance", "holdings", "allocation", "exposure", "pnl"]):
            return UserIntent.PORTFOLIO_CHECK, {"confidence": 0.8}
        if any(x in tokens for x in ["risk", "safe", "danger", "drawdown", "volatility", "position", "sizing", "stop", "loss", "leverage", "sl"]):
            return UserIntent.RISK_CHECK, {"confidence": 0.8}
        if any(x in tokens for x in ["explain", "rsi", "macd", "ema", "sma", "bollinger", "support", "resistance", "strategy", "candle", "trend"]):
            return UserIntent.EDUCATION, {"confidence": 0.8}
        if "what is" in msg or "how does" in msg:
            return UserIntent.EDUCATION, {"confidence": 0.8}
        return UserIntent.MARKET_ANALYSIS, {"confidence": 0.6}

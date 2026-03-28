import json
import logging
import re
from enum import Enum
from typing import Any, Dict, List, Tuple

import httpx


logger = logging.getLogger(__name__)


class UserIntent(str, Enum):
    SMALL_TALK = "small_talk"
    MARKET_ANALYSIS = "market_analysis"
    TRADE_EXECUTION = "trade_execution"
    EDUCATION = "education"
    PORTFOLIO_CHECK = "portfolio_check"
    RISK_CHECK = "risk_check"
    CLARIFICATION = "clarification"


class IntentClassifierService:
    def __init__(self, ollama_url: str, ollama_model: str, enabled: bool = True, use_llm_classify: bool = False):
        self.ollama_url = ollama_url
        self.ollama_model = ollama_model
        self.enabled = enabled
        self.use_llm_classify = use_llm_classify

    async def classify(self, message: str, history: List[dict]) -> Tuple[UserIntent, Dict[str, Any]]:
        if not self.enabled or not self.use_llm_classify:
            return self._fallback_classify(message)

        system = """You are an intent classifier for a trading assistant.
Classify the user's intent into one of:
small_talk, market_analysis, trade_execution, education, portfolio_check, risk_check, clarification

Output JSON only:
{"intent":"market_analysis","confidence":0.9,"parameters":{"symbol":"HBAR/USDT","action":"","amount":0}}
"""
        context_lines = [f"{m.get('role', 'user')}: {m.get('content', '')}" for m in (history or [])[-3:]]
        context_lines.append(f"user: {message}")
        context = "\n".join(context_lines)

        try:
            response = await self._call_ollama(system, context)
            data = json.loads((response or "").strip())
            intent_raw = str(data.get("intent", UserIntent.SMALL_TALK.value))
            intent = UserIntent(intent_raw) if intent_raw in {i.value for i in UserIntent} else UserIntent.SMALL_TALK
            parameters = data.get("parameters", {}) if isinstance(data.get("parameters", {}), dict) else {}
            confidence = data.get("confidence", 0.5)
            try:
                parameters["confidence"] = max(0.0, min(1.0, float(confidence)))
            except (TypeError, ValueError):
                parameters["confidence"] = 0.5
            parameters["intent_label"] = intent.value
            parameters["ambiguous"] = parameters["confidence"] < 0.75 or intent == UserIntent.CLARIFICATION
            return intent, parameters
        except Exception as exc:
            logger.warning("Intent classifier fallback (%s)", exc)
            return self._fallback_classify(message)

    async def _call_ollama(self, system: str, context: str) -> str:
        payload = {
            "model": self.ollama_model,
            "prompt": f"{system}\n\n{context}",
            "stream": False,
            "options": {"temperature": 0.0, "num_predict": 200},
        }
        async with httpx.AsyncClient(timeout=15.0) as client:
            resp = await client.post(f"{self.ollama_url}/api/generate", json=payload)
            resp.raise_for_status()
            return resp.json().get("response", "")

    def _fallback_classify(self, message: str) -> Tuple[UserIntent, Dict[str, Any]]:
        msg = (message or "").lower()
        normalized = re.sub(r"[^a-z0-9 ]+", " ", msg)
        tokens = [t for t in normalized.split() if t]
        greeting_tokens = {"hi", "hello", "hey", "bonjour", "salut"}
        if tokens and all(t in greeting_tokens for t in tokens):
            return UserIntent.SMALL_TALK, {
                "confidence": 0.95,
                "intent_label": UserIntent.SMALL_TALK.value,
                "ambiguous": False,
            }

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
            return UserIntent.EDUCATION, {
                "confidence": 0.9,
                "intent_label": UserIntent.EDUCATION.value,
                "ambiguous": False,
            }

        has_trade_words = any(x in tokens for x in ["buy", "sell", "long", "short", "entry", "exit", "tp"])
        has_trade_command_cue = (
            bool(re.match(r"^\s*(please\s+)?(buy|sell|long|short)\b", msg))
            or any(p in msg for p in ["place order", "execute", "market buy", "market sell", "open position", "close position"])
        )
        if has_trade_words and has_trade_command_cue:
            return UserIntent.TRADE_EXECUTION, {
                "confidence": 0.88,
                "intent_label": UserIntent.TRADE_EXECUTION.value,
                "ambiguous": False,
            }
        if any(x in tokens for x in ["portfolio", "wallet", "balance", "holdings", "allocation", "exposure", "pnl"]):
            return UserIntent.PORTFOLIO_CHECK, {
                "confidence": 0.9,
                "intent_label": UserIntent.PORTFOLIO_CHECK.value,
                "ambiguous": False,
            }
        if any(x in tokens for x in ["risk", "safe", "danger", "drawdown", "volatility", "position", "sizing", "stop", "loss", "leverage", "sl"]):
            return UserIntent.RISK_CHECK, {
                "confidence": 0.88,
                "intent_label": UserIntent.RISK_CHECK.value,
                "ambiguous": False,
            }
        if any(x in tokens for x in ["explain", "rsi", "macd", "ema", "sma", "bollinger", "support", "resistance", "strategy", "candle", "trend"]):
            return UserIntent.EDUCATION, {
                "confidence": 0.82,
                "intent_label": UserIntent.EDUCATION.value,
                "ambiguous": False,
            }
        if "what is" in msg or "how does" in msg:
            return UserIntent.EDUCATION, {
                "confidence": 0.8,
                "intent_label": UserIntent.EDUCATION.value,
                "ambiguous": False,
            }

        # If action terms are present without a clear command, route to clarification.
        if has_trade_words and not has_trade_command_cue:
            return UserIntent.CLARIFICATION, {
                "confidence": 0.42,
                "intent_label": UserIntent.CLARIFICATION.value,
                "ambiguous": True,
                "reason": "trade_terms_without_clear_execution_command",
            }

        return UserIntent.MARKET_ANALYSIS, {
            "confidence": 0.7,
            "intent_label": UserIntent.MARKET_ANALYSIS.value,
            "ambiguous": True,
        }

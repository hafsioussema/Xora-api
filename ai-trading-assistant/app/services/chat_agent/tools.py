import re
import structlog
from typing import Dict, Any

from app.services.intent_classifier import UserIntent
from .utils import (
    DEFAULT_SYMBOL,
    SUPPORTED_SYMBOL_SET,
    SUPPORTED_BASE_ASSETS,
    DEFAULT_TIMEFRAME,
    SUPPORTED_TIMEFRAME_SET,
    SYMBOL_ALIASES,
)
from app.services.function_calling import SUPPORTED_TIMEFRAMES

logger = structlog.get_logger(__name__)


class ChatAgentToolsMixin:
    """Handles mapping intents/text to tools and executing them."""

    def _extract_symbol(self, msg: str) -> str:
        upper_msg = (msg or "").upper()
        pair_match = re.search(r'\b([A-Z0-9]{2,10}/[A-Z0-9]{2,10})\b', upper_msg)
        if pair_match:
            candidate = pair_match.group(1)
            if candidate in SUPPORTED_SYMBOL_SET:
                return candidate

        normalized = (msg or "").lower()
        for phrase, ticker in SYMBOL_ALIASES.items():
            normalized = normalized.replace(phrase, ticker)
        tokens = re.findall(r"\b[A-Z]{2,10}\b", normalized.upper())

        blocked = {
            "BUY", "SELL", "WHAT", "HOW", "PRICE", "SHOW", "LONG", "SHORT",
            "RISK", "SAFE", "PREDICT", "FORECAST", "PORTFOLIO", "ANALYSIS", "TREND",
        }
        for token in tokens:
            if token in blocked:
                continue
            if token in SUPPORTED_BASE_ASSETS:
                candidate = f"{token}/USDT"
                if candidate in SUPPORTED_SYMBOL_SET:
                    return candidate
        return DEFAULT_SYMBOL

    def _extract_timeframe(self, msg: str) -> str:
        normalized = (msg or "").lower()
        if any(k in normalized for k in ["4h", "240m", "4 hour", "4-hour"]):
            return "4h" if "4h" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME
        if any(k in normalized for k in ["1d", "daily", "24h", "1 day", "day"]):
            return "1d" if "1d" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME
        return "1h" if "1h" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME

    def _extract_amount(self, msg: str) -> float:
        match = re.search(r'\b(\d+(\.\d+)?)\b', msg)
        return float(match.group(1)) if match else 0.0

    def _preferred_tool_for_message(self, intent: UserIntent, message: str) -> str | None:
        msg = (message or "").lower()
        indicator_keywords = (
            "rsi", "macd", "bollinger", "support", "resistance", "ema", "sma", "trend analysis", "momentum"
        )
        price_keywords = (r"\bprice\b", r"\bcost\b", r"\bquote\b", r"\bspot\b", r"\blast price\b", r"\bcurrent price\b")

        overview_phrasing = (
            "market overview", "clear market overview", "big picture", "overall view",
            "summarize", "summary", "synthesize", "educational question"
        )
        if any(p in msg for p in overview_phrasing):
            return None

        open_ended_markers = (
            "should", "why", "how", "explain", "analyze", "analysis", "what do you think",
            "walk me through", "help me understand", "what matters", "what to watch",
            "bull case", "bear case", "pros and cons", "setup", "invalidation",
        )
        is_open_ended = any(marker in msg for marker in open_ended_markers)
        token_count = len(re.findall(r"\w+", msg))

        if any(re.search(k, msg) for k in price_keywords):
            return "get_price"

        educational_phrasing = ("what is", "what are", "how does", "how do", "explain", "tell me about", "define", "meaning of")
        if intent == UserIntent.EDUCATION or any(p in msg for p in educational_phrasing):
            if any(k in msg for k in indicator_keywords):
                return "explain"
            return None

        predict_keywords = (r"\bpredict\b", r"\bforecast\b", r"\bprojection\b", r"\bnext move\b", r"\bsignal\b")
        risk_keywords = (r"\brisk\b", r"\bsafe\b", r"\bdanger\b", r"\bleverage\b", r"\bstop loss\b", r"\bdrawdown\b", r"\bvolatility\b", r"\bposition size\b")

        if is_open_ended:
            return None

        if token_count > 8:
            return None

        if any(re.search(k, msg) for k in predict_keywords):
            return "predict"
        if intent == UserIntent.MARKET_ANALYSIS and any(k in msg for k in indicator_keywords):
            return "explain"
        if any(re.search(k, msg) for k in risk_keywords):
            return "risk"
        return None

    @staticmethod
    def _allowed_tools_for_intent(intent: UserIntent) -> list[str]:
        if intent == UserIntent.SMALL_TALK:
            return []
        if intent == UserIntent.TRADE_EXECUTION:
            return []
        if intent == UserIntent.PORTFOLIO_CHECK:
            return ["portfolio", "get_price", "risk"]
        if intent == UserIntent.RISK_CHECK:
            return ["risk", "get_price", "predict", "explain"]
        if intent == UserIntent.EDUCATION:
            return ["get_price", "predict", "risk", "explain"]
        if intent == UserIntent.CLARIFICATION:
            return ["get_price", "predict", "risk", "explain", "portfolio"]
        return ["get_price", "predict", "risk", "explain", "portfolio"]

    @classmethod
    def _is_tool_allowed_for_intent(cls, tool_name: str, intent: UserIntent | None) -> bool:
        if not tool_name or tool_name == "none":
            return True
        if intent is None:
            return tool_name in {"get_price", "portfolio", "predict", "risk", "explain"}
        return tool_name in cls._allowed_tools_for_intent(intent)

    async def _execute_tool(
        self,
        name: str,
        args: Dict,
        user_id: str,
        intent: UserIntent | None = None,
    ) -> Any:
        try:
            sym = (args.get("symbol", DEFAULT_SYMBOL) or DEFAULT_SYMBOL).upper().strip()
            if "/" not in sym:
                sym = f"{sym}/USDT"
            if sym not in SUPPORTED_SYMBOL_SET:
                allowed = ", ".join(SUPPORTED_SYMBOLS[:8])
                return {
                    "error": f"Symbol not supported: {sym}",
                    "suggestion": f"Try one of: {allowed}",
                }

            tf = (args.get("timeframe", DEFAULT_TIMEFRAME) or DEFAULT_TIMEFRAME).lower().strip()
            if tf not in SUPPORTED_TIMEFRAME_SET:
                allowed_tf = ", ".join(SUPPORTED_TIMEFRAMES)
                return {"error": f"Invalid timeframe: {tf}", "suggestion": f"Use: {allowed_tf}"}

            if not self._is_tool_allowed_for_intent(name, intent):
                return {
                    "error": f"Tool '{name}' is not allowed for intent '{intent.value if intent else 'unknown'}'",
                    "suggestion": "Ask about price, prediction, risk, market analysis, or portfolio instead.",
                }

            if name == "get_price":
                try:
                    price = await self.sandbox._get_current_price(sym.split("/")[0])
                    return {"symbol": sym, "price": price}
                except Exception as exc:
                    logger.debug("Silenced exception", exc_info=True)
                    return {"error": f"Price fetch failed: {str(exc)[:100]}"}

            if name in {"buy", "sell"}:
                return {
                    "error": "Trade execution is disabled in chat.",
                    "suggestion": "Ask whether the setup looks bullish or bearish, what risk to watch, or where entries and exits may be.",
                }

            if name == "portfolio":
                try:
                    return await self.sandbox.get_portfolio(user_id)
                except Exception as exc:
                    logger.debug("Silenced exception", exc_info=True)
                    return {"error": f"Portfolio fetch failed: {str(exc)[:100]}"}

            if name == "predict":
                try:
                    return await self.prediction_orch.predict(sym, tf) or {"error": "Prediction failed"}
                except Exception as exc:
                    logger.debug("Silenced exception", exc_info=True)
                    return {"error": f"Prediction failed: {str(exc)[:100]}"}

            if name == "risk":
                try:
                    return await self.risk_orch.risk_svc.get_risk_assessment(sym, tf) or {"error": "Risk assessment failed"}
                except Exception as exc:
                    logger.debug("Silenced exception", exc_info=True)
                    return {"error": f"Risk failed: {str(exc)[:100]}"}

            if name == "explain":
                try:
                    return await self.explanation_orch.explain(sym, tf) or {"error": "Explanation failed"}
                except Exception as exc:
                    logger.debug("Silenced exception", exc_info=True)
                    return {"error": f"Explanation failed: {str(exc)[:100]}"}

            return {"error": f"Unknown tool: {name}"}
        except Exception as exc:
            logger.error("Tool execution error: %s", name, exc_info=True)
            return {"error": "Tool execution failed", "details": str(exc)[:100]}

    def _format_tool_output(self, tool_name: str, output: dict) -> str:
        if not output: return "Done."
        
        if tool_name == "get_price":
            return f" **{output.get('symbol')}**: ${output.get('price', 0):,.6f}"
            
        if tool_name in ["buy", "sell"]:
            return (
                "Trade execution is disabled in chat.\n"
                "Ask for setup quality, risk, or entry/exit planning instead."
            )
                    
        if tool_name == "portfolio":
            bal = output.get('usdt_balance', 0)
            total = output.get('total_value', 0)
            base = f" **Portfolio**\nTotal Value: **${total:,.2f}**\nUSDT: ${bal:,.2f}"
            pos = output.get('positions', {})
            if pos:
                base += "\n\n**Positions:**"
                for s, d in pos.items():
                    if d.get('amount', 0) > 0:
                        base += f"\n• {s}: {d['amount']:.2f} (${d['current_value']:.2f})"
            return base

        if tool_name == "predict":
            pred = output.get('prediction', 'neutral').upper()
            conf = output.get('confidence', 0) * 100
            emoji = "" if pred == "BULLISH" else "" if pred == "BEARISH" else ""
            return f"{emoji} **Prediction: {pred}**\nConfidence: {conf:.1f}%"

        if tool_name == "risk":
            score = output.get('risk_score', 0)
            level = output.get('risk_level', 'unknown').upper()
            return f" **Risk Level: {level}** (Score: {score:.1f}/100)"

        if tool_name == "explain":
            return self._build_explain_narrative(output)

        return "Command completed."

    def _build_explain_narrative(self, output: dict) -> str:
        narrative = output.get('narrative')
        if narrative:
            return f" **Market Analysis**\n\n{narrative}"

        symbol = output.get('symbol', 'Unknown')
        prediction = output.get('prediction', '')
        confidence = output.get('confidence', 0)
        features = output.get('feature_importances') or output.get('features') or []
        status = output.get('status', '')

        if status == 'no_prediction':
            return f" **Market Analysis** — {symbol}\n\nNo prediction data available yet. Run a prediction first."
        if status == 'error':
            return f" **Market Analysis** — {symbol}\n\n {output.get('message', 'Explanation service error.')}"

        lines = [f" **Market Analysis** — {symbol}"]

        if prediction:
            emoji = "" if prediction.lower() == "bullish" else "" if prediction.lower() == "bearish" else ""
            conf_pct = confidence * 100 if isinstance(confidence, float) and confidence <= 1 else confidence
            lines.append(f"\n{emoji} **Direction: {prediction.upper()}** (Confidence: {conf_pct:.1f}%)")

        if features and isinstance(features, list):
            lines.append("\n**Key Drivers:**")
            for i, feat in enumerate(features[:6]):
                name = feat.get('feature') or feat.get('name', f'Feature {i+1}')
                importance = feat.get('importance', feat.get('weight', 0))
                direction = feat.get('direction', '')
                arrow = "↑" if direction == 'positive' else "↓" if direction == 'negative' else "•"
                lines.append(f"  {arrow} **{name}**: {abs(importance):.4f}")

        if not prediction and not features:
            lines.append("\nNo detailed explanation data available.")

        return "\n".join(lines)

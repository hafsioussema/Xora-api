import logging
import re
from typing import Any, Dict, Tuple
from app.services.sandbox import SandboxService
from app.services.orchestrators import PredictionOrchestrator, RiskOrchestrator, ExplanationOrchestrator
from app.services.intent_classifier import UserIntent
from motor.motor_asyncio import AsyncIOMotorDatabase
from app.services.function_calling import SUPPORTED_SYMBOLS, SUPPORTED_TIMEFRAMES
from app.services.strategy_engine import StrategyService
from app.services.nl_strategy_parser import NLStrategyParserService

logger = logging.getLogger(__name__)

SUPPORTED_SYMBOL_SET = {s.upper() for s in SUPPORTED_SYMBOLS}
SUPPORTED_BASE_ASSETS = {s.split("/")[0] for s in SUPPORTED_SYMBOL_SET}
DEFAULT_SYMBOL = "HBAR/USDT" if "HBAR/USDT" in SUPPORTED_SYMBOL_SET else next(iter(SUPPORTED_SYMBOL_SET), "HBAR/USDT")
SUPPORTED_TIMEFRAME_SET = {t.lower() for t in SUPPORTED_TIMEFRAMES}
DEFAULT_TIMEFRAME = "1h" if "1h" in SUPPORTED_TIMEFRAME_SET else next(iter(SUPPORTED_TIMEFRAME_SET), "1h")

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

class ToolExecutor:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.sandbox = SandboxService(db)
        self.prediction_orch = PredictionOrchestrator(db)
        self.risk_orch = RiskOrchestrator(db)
        self.explanation_orch = ExplanationOrchestrator(db)

    async def execute_tool(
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

            if not self.is_tool_allowed_for_intent(name, intent):
                return {
                    "error": f"Tool '{name}' is not allowed for intent '{intent.value if intent else 'unknown'}'",
                    "suggestion": "Use trade intent for buy/sell actions.",
                }

            if name == "get_price":
                try:
                    price = await self.sandbox._get_current_price(sym.split("/")[0])
                    return {"symbol": sym, "price": price}
                except Exception as exc:
                    return {"error": f"Price fetch failed: {str(exc)[:100]}"}

            if name in {"buy", "sell"}:
                try:
                    amount = float(args.get("amount", 0))
                    if amount <= 0:
                        return {"error": "Amount must be > 0", "suggestion": "Try: buy 100 HBAR"}
                    if amount > 100000:
                        return {
                            "error": f"Amount too large ({amount}). Max: 100000",
                            "suggestion": "Start smaller (e.g., 100-1000)",
                        }
                    result = await self.sandbox.execute_trade(sym, name, amount, user_id)
                    return result or {"error": "Trade execution failed"}
                except ValueError:
                    return {"error": f"Invalid amount: {args.get('amount')}", "suggestion": "Use numbers, e.g., 100"}
                except Exception as exc:
                    logger.error("Trade error: %s", exc)
                    return {"error": f"Trade failed: {str(exc)[:100]}"}

            if name == "portfolio":
                try:
                    return await self.sandbox.get_portfolio(user_id)
                except Exception as exc:
                    return {"error": f"Portfolio fetch failed: {str(exc)[:100]}"}

            if name == "predict":
                try:
                    return await self.prediction_orch.predict(sym, tf) or {"error": "Prediction failed"}
                except Exception as exc:
                    return {"error": f"Prediction failed: {str(exc)[:100]}"}

            if name == "risk":
                try:
                    return await self.risk_orch.evaluate(sym, tf) or {"error": "Risk assessment failed"}
                except Exception as exc:
                    return {"error": f"Risk failed: {str(exc)[:100]}"}

            if name == "explain":
                try:
                    return await self.explanation_orch.explain(sym, tf) or {"error": "Explanation failed"}
                except Exception as exc:
                    return {"error": f"Explanation failed: {str(exc)[:100]}"}

            if name == "build_strategy":
                try:
                    text = args.get("strategy_text", "")
                    if not text:
                        return {"error": "Strategy text is required"}
                    
                    parser = NLStrategyParserService()
                    parsed = await parser.parse(text, symbol=sym, timeframe=tf)
                    
                    if parsed.get("status") == "error" or parsed.get("rejected"):
                        msg = parsed.get("message", "Parsing failed")
                        return {"error": "Failed to generate strategy", "suggestion": msg}
                    
                    strategy_data = parsed.get("strategy")
                    if not strategy_data:
                        return {"error": "Parser returned no strategy data"}
                    
                    strategy_svc = StrategyService(self.db)
                    created = await strategy_svc.create_strategy(user_id, strategy_data)
                    return {
                        "status": "success",
                        "strategy_id": str(created.get("_id", "")),
                        "details": strategy_data
                    }
                except Exception as exc:
                    return {"error": f"Strategy building failed: {str(exc)[:100]}"}

            return {"error": f"Unknown tool: {name}"}
        except Exception as exc:
            logger.error("Tool execution error: %s", name, exc_info=True)
            return {"error": "Tool execution failed", "details": str(exc)[:100]}

    @staticmethod
    def allowed_tools_for_intent(intent: UserIntent) -> list[str]:
        if intent == UserIntent.SMALL_TALK:
            return []
        if intent == UserIntent.TRADE_EXECUTION:
            return ["get_price", "buy", "sell", "portfolio", "predict", "risk", "explain"]
        if intent == UserIntent.PORTFOLIO_CHECK:
            return ["portfolio", "get_price", "risk"]
        if intent == UserIntent.RISK_CHECK:
            return ["risk", "get_price", "predict", "explain"]
        if intent == UserIntent.EDUCATION:
            return ["get_price", "predict", "risk", "explain"]
        if intent == UserIntent.CLARIFICATION:
            return ["get_price", "predict", "risk", "explain", "portfolio"]
        if intent == UserIntent.STRATEGY_BUILDER:
            return ["build_strategy", "get_price", "explain"]
        return ["get_price", "predict", "risk", "explain", "portfolio"]

    @classmethod
    def is_tool_allowed_for_intent(cls, tool_name: str, intent: UserIntent | None) -> bool:
        if not tool_name or tool_name == "none":
            return True
        if intent is None:
            return tool_name not in {"buy", "sell"}
        if tool_name in {"buy", "sell"} and intent != UserIntent.TRADE_EXECUTION:
            return False
        return tool_name in cls.allowed_tools_for_intent(intent)

    def extract_symbol(self, msg: str) -> str:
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

    def extract_timeframe(self, msg: str) -> str:
        normalized = (msg or "").lower()
        if any(k in normalized for k in ["4h", "240m", "4 hour", "4-hour"]):
            return "4h" if "4h" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME
        if any(k in normalized for k in ["1d", "daily", "24h", "1 day", "day"]):
            return "1d" if "1d" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME
        return "1h" if "1h" in SUPPORTED_TIMEFRAME_SET else DEFAULT_TIMEFRAME

    def extract_amount(self, msg: str) -> float:
        match = re.search(r'\b(\d+(\.\d+)?)\b', msg)
        return float(match.group(1)) if match else 0.0

    def parse_intent_local(self, message: str) -> Tuple[str, Dict]:
        msg = message.lower().strip()
        symbol = self.extract_symbol(msg)
        timeframe = self.extract_timeframe(msg)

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
            if not (
                re.match(r"^(please\s+)?(buy|purchase|long)\b", msg)
                or any(p in msg for p in ["place order", "execute", "market buy", "open position"])
            ):
                return "explain", {"symbol": symbol, "timeframe": timeframe}
            amt = self.extract_amount(msg)
            return "buy", {"symbol": symbol, "amount": amt}
            
        if any(w in msg for w in ["sell", "dump", "short", "exit", "close position", "take profit"]):
            if not (
                re.match(r"^(please\s+)?(sell|dump|short)\b", msg)
                or any(p in msg for p in ["place order", "execute", "market sell", "close position"])
            ):
                return "explain", {"symbol": symbol, "timeframe": timeframe}
            amt = self.extract_amount(msg)
            return "sell", {"symbol": symbol, "amount": amt}
            
        if any(w in msg for w in ["portfolio", "holdings", "wallet", "balance", "allocation", "exposure"]):
            return "portfolio", {}
            
        if any(w in msg for w in ["predict", "forecast", "direction", "signal", "next move", "probability"]):
            return "predict", {"symbol": symbol, "timeframe": timeframe}
            
        if any(w in msg for w in ["risk", "safe", "danger", "drawdown", "stop loss", "position size", "volatility", "leverage"]):
            return "risk", {"symbol": symbol, "timeframe": timeframe}

        strategy_phrases = ["create strategy", "build strategy", "new strategy", "make a strategy", "test a strategy", "if price", "when rsi", "buy when"]
        if any(w in msg for w in strategy_phrases):
            return "build_strategy", {"strategy_text": message, "symbol": symbol, "timeframe": timeframe}

        if any(w in msg for w in ["explain", "analysis", "why", "trend", "support", "resistance", "rsi", "macd", "ema", "bollinger", "strategy"]):
            return "explain", {"symbol": symbol, "timeframe": timeframe}

        return "none", {}

    def preferred_tool_for_message(self, intent: UserIntent, message: str) -> str | None:
        msg = (message or "").lower()
        indicator_keywords = (
            "rsi", "macd", "bollinger", "support", "resistance", "ema", "sma", "trend analysis", "momentum"
        )

        overview_phrasing = (
            "market overview", "clear market overview", "big picture", "overall view",
            "summarize", "summary", "synthesize", "educational question"
        )
        if any(p in msg for p in overview_phrasing):
            return None

        educational_phrasing = ("what is", "what are", "how does", "how do", "explain", "tell me about", "define", "meaning of")
        if intent == UserIntent.EDUCATION or any(p in msg for p in educational_phrasing):
            if any(k in msg for k in indicator_keywords):
                return "explain"
            return None

        predict_keywords = (r"\bpredict\b", r"\bforecast\b", r"\bprojection\b", r"\bnext move\b", r"\bsignal\b")
        risk_keywords = (r"\brisk\b", r"\bsafe\b", r"\bdanger\b", r"\bleverage\b", r"\bstop loss\b", r"\bdrawdown\b", r"\bvolatility\b", r"\bposition size\b")

        if any(re.search(k, msg) for k in predict_keywords):
            return "predict"
        if intent == UserIntent.MARKET_ANALYSIS and any(k in msg for k in indicator_keywords):
            return "explain"
        if any(re.search(k, msg) for k in risk_keywords):
            return "risk"
        return None

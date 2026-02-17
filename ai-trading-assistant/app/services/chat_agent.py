"""
Chat Agent Service — Hybrid Architecture with Ollama.
1. Attempts to use local Ollama LLM for "smart" responses (no API keys needed!).
2. If Ollama is offline or fails, falls back to local keyword parsing.
3. This ensures 100% uptime for the user while offering LLM capabilities when available.

OLLAMA SETUP:
1. Install Ollama: https://ollama.com/download
2. Pull a model: `ollama pull llama3.2:latest` (or mistral, gemma2, etc.)
3. Run: `ollama serve` (starts on http://localhost:11434 by default)
4. Configure in .env: OLLAMA_BASE_URL=http://localhost:11434, OLLAMA_MODEL=llama3.2:latest
"""
import logging
import httpx
import json
import asyncio
import re
import random
from typing import List, Dict, Any, Optional, Tuple

from app.config import settings
from app.services.sandbox import SandboxService
from app.services.orchestrators import PredictionOrchestrator, RiskOrchestrator, ExplanationOrchestrator
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from motor.motor_asyncio import AsyncIOMotorDatabase

logger = logging.getLogger(__name__)

# ── Ollama Prompt ──────────────────────────────────────────

UNIFIED_SYSTEM = """You are MarketMind, a ChatGPT-style trading copilot built on Ollama (local & private).

You help traders with market questions, risk checks, and strategy framing. Be clear, concise, and practical.

Available tools:
    get_price(symbol) - Get current price
    buy(symbol, amount) - Buy cryptocurrency
    sell(symbol, amount) - Sell cryptocurrency
    portfolio() - Show user portfolio
    predict(symbol, timeframe) - AI prediction (bullish/bearish/neutral)
    risk(symbol, timeframe) - Risk assessment
    explain(symbol, timeframe) - Detailed market analysis

OUTPUT RULES:
1) If you need a tool, output JSON on the FIRST line exactly:
     TOOL:{"tool":"tool_name","args":{"symbol":"HBAR/USDT","timeframe":"1h"}}
2) Then answer in 3-6 short sentences or 3-5 bullets. Keep it like ChatGPT: direct, helpful, and actionable.
3) If you do not need a tool, answer directly.

STYLE:
- Start with a one-line takeaway.
- Provide 2-4 key points (trend, momentum, risk, invalidation).
- End with a short next step question.
- Avoid hype. Include a light risk note when discussing trades.

DEFAULTS: symbol = HBAR/USDT, timeframe = 1h
"""


class ChatAgentService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.sandbox = SandboxService(db)
        self.prediction_orch = PredictionOrchestrator(db)
        self.risk_orch = RiskOrchestrator(db)
        self.explanation_orch = ExplanationOrchestrator(db)
        self.market_repo = MarketDataRepository(db)
        self.risk_repo = RiskSignalsRepository(db)
        self.ollama_url = settings.ollama_base_url
        self.ollama_model = settings.ollama_model
        self.ollama_enabled = settings.ollama_enabled

    # ── Public ────────────────────────────────────────────────

    async def process_message(
        self,
        message: str,
        history: List[Dict[str, str]] | None = None,
        user_id: str = "default",
    ) -> Dict[str, Any]:
        history = history or []

        print(f"DEBUG: Processing message. Ollama enabled: {self.ollama_enabled}", flush=True)

        # 1. Try Ollama (Primary) - 100% local, no rate limits!
        if self.ollama_enabled:
            try:
                print("DEBUG: Calling _process_with_ollama...", flush=True)
                return await self._process_with_ollama(message, history, user_id)
            except Exception as e:
                logger.warning("Ollama failed/offline (%s). Falling back to local.", e)
                print(f"DEBUG: Ollama exception: {e}", flush=True)
                # Fallthrough to local
        
        # 2. Local Fallback (Secondary) - Guaranteed to work
        print("DEBUG: Using local fallback...", flush=True)
        notice = (
            f"⚠️ Ollama offline at {self.ollama_url}. "
            "Using local fallback responses."
        )
        return await self._process_locally(message, user_id, notice)

    # ── Ollama Logic ──────────────────────────────────────────

    async def _process_with_ollama(self, message: str, history: List[dict], user_id: str) -> Dict[str, Any]:
        """
        Use local Ollama LLM for intelligent responses.
        
        Benefits of Ollama over cloud APIs:
        - ✅ 100% local & private (no data leaves your machine)
        - ✅ No API keys or rate limits
        - ✅ Fast responses (runs on your GPU/CPU)
        - ✅ Free forever
        - ✅ Multiple model options (llama, mistral, gemma, etc.)
        """
        context = await self._build_context(message, history)
        
        # Call local Ollama instance
        raw = await self._call_ollama(UNIFIED_SYSTEM, context)

        # Parse output (same format as Gemini)
        tool_name = "none"
        tool_args = {}
        response_text = raw.strip()

        if response_text.startswith("TOOL:"):
            first_newline = response_text.find("\n")
            if first_newline == -1:
                tool_line = response_text[5:]
                response_text = ""
            else:
                tool_line = response_text[5:first_newline].strip()
                response_text = response_text[first_newline + 1:].strip()

            try:
                tool_data = json.loads(tool_line)
                tool_name = tool_data.get("tool", "none")
                tool_args = tool_data.get("args", {})
            except json.JSONDecodeError:
                pass

        # Execute tool
        tool_output = None
        if tool_name != "none":
            logger.info("🤖 Ollama Tool: %s %s", tool_name, tool_args)
            tool_output = await self._execute_tool(tool_name, tool_args, user_id)
            
            # If LLM didn't provide text response, generate one
            if not response_text:
                response_text = self._format_tool_output(tool_name, tool_output)

        if not response_text:
            response_text = "I processed that for you."

        return {
            "response": response_text,
            "tool": tool_name,
            "tool_output": tool_output,
            "thought": f"Ollama ({self.ollama_model})",
        }

    async def _call_ollama(self, system: str, user_msg: str) -> str:
        """
        Call local Ollama API with retry logic.
        """
        import asyncio
        
        url = f"{self.ollama_url}/api/generate"
        print(f"DEBUG: Trying to call Ollama at {url}", flush=True)
        
        payload = {
            "model": self.ollama_model,
            "prompt": f"{system}\n\n{user_msg}",
            "stream": False,
            "options": {
                "temperature": 0.7,
                "num_predict": 800,  # max tokens
            }
        }

        max_retries = 4
        last_error = None

        for attempt in range(1, max_retries + 1):
            try:
                print(f"DEBUG: Attempt {attempt} connecting to {url}...", flush=True)
                async with httpx.AsyncClient(timeout=60.0) as client:
                    resp = await client.post(url, json=payload)
                    
                    print(f"DEBUG: Response status: {resp.status_code}", flush=True)
                    if resp.status_code == 200:
                        try:
                            res_text = resp.json()["response"]
                            print(f"DEBUG: Ollama success. Length: {len(res_text)}", flush=True)
                            return res_text
                        except (KeyError, json.JSONDecodeError) as e:
                            print(f"DEBUG: JSON Parse error: {e}", flush=True)
                            return ""
                    
                    last_error = RuntimeError(f"Ollama Error {resp.status_code}: {resp.text}")
                    print(f"DEBUG: Server error: {last_error}", flush=True)

            except (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout) as e:
                print(f"DEBUG: Connection error: {e}", flush=True)
                last_error = e
                if attempt < max_retries:
                    wait = (2 ** (attempt - 1)) + random.uniform(0, 0.5)
                    logger.warning("⚠️ Ollama attempt %d/%d failed (%s), retrying in %.1fs…", attempt, max_retries, type(e).__name__, wait)
                    await asyncio.sleep(wait)
                    continue

            # Non-retryable server error
            if last_error and not isinstance(last_error, (httpx.ConnectError, httpx.ReadTimeout, httpx.ConnectTimeout)):
                break

        logger.error("❌ Ollama failed after %d attempts: %s", max_retries, last_error)
        raise last_error or RuntimeError(
            f"Ollama offline or unreachable at {self.ollama_url} (model: {self.ollama_model})"
        )

    # ── Local Fallback Logic ──────────────────────────────────

    async def _process_locally(self, message: str, user_id: str, notice: str | None = None) -> Dict[str, Any]:
        """Keyword-based intent parsing when LLM fails."""
        logger.info("⚡ Using Local Fallback for: %s", message)
        
        tool_name, tool_args = self._parse_intent_local(message)
        tool_output = None
        
        if tool_name != "none":
            tool_output = await self._execute_tool(tool_name, tool_args, user_id)
            
        response_text = self._format_response_local(message, tool_name, tool_output)
        if notice:
            response_text = f"{notice}\n\n{response_text}"
        
        return {
            "response": response_text,
            "tool": tool_name,
            "tool_output": tool_output,
            "thought": "Local Fallback (Ollama offline)",
        }

    def _parse_intent_local(self, message: str) -> Tuple[str, Dict]:
        msg = message.lower().strip()
        symbol = self._extract_symbol(msg)
        timeframe = self._extract_timeframe(msg)

        if any(w in msg for w in ["price", "cost", "quote", "worth"]):
            return "get_price", {"symbol": symbol}
        
        if any(w in msg for w in ["buy", "purchase", "long"]):
            amt = self._extract_amount(msg)
            return "buy", {"symbol": symbol, "amount": amt}
            
        if any(w in msg for w in ["sell", "dump", "short"]):
            amt = self._extract_amount(msg)
            return "sell", {"symbol": symbol, "amount": amt}
            
        if any(w in msg for w in ["portfolio", "holdings", "wallet", "balance"]):
            return "portfolio", {}
            
        if any(w in msg for w in ["predict", "forecast", "direction"]):
            return "predict", {"symbol": symbol, "timeframe": timeframe}
            
        if any(w in msg for w in ["risk", "safe", "danger"]):
            return "risk", {"symbol": symbol, "timeframe": timeframe}

        if any(w in msg for w in ["explain", "analysis", "why"]):
            return "explain", {"symbol": symbol, "timeframe": timeframe}

        return "none", {}

    def _format_response_local(self, message: str, tool_name: str, output: Any) -> str:
        """Templates for local response."""
        if tool_name == "none":
            return (
                "🤖 **Local Mode**\n"
                "AI brain (Ollama) is currently offline. I'm using keyword-based commands!\n\n"
                "Try:\n"
                "• \"Price HBAR\"\n"
                "• \"Buy 100 HBAR\"\n"
                "• \"Predict HBAR\"\n"
                "• \"Show portfolio\"\n\n"
                "💡 **Tip**: Start Ollama with `ollama serve` to enable full AI chat!"
            )
        
        if output and output.get("error"):
            return f"⚠️ Error: {output['error']}"

        return self._format_tool_output(tool_name, output)

    # ── Shared Tools ──────────────────────────────────────────

    async def _execute_tool(self, name: str, args: Dict, user_id: str) -> Any:
        try:
            sym = args.get("symbol", "HBAR/USDT").upper()
            if "/" not in sym: sym = f"{sym}/USDT"
            tf = args.get("timeframe", "1h")

            if name == "get_price":
                price = await self.sandbox._get_current_price(sym.split("/")[0])
                return {"symbol": sym, "price": price}
            if name == "buy":
                return await self.sandbox.execute_trade(sym, "buy", float(args.get("amount", 0)), user_id)
            if name == "sell":
                return await self.sandbox.execute_trade(sym, "sell", float(args.get("amount", 0)), user_id)
            if name == "portfolio":
                return await self.sandbox.get_portfolio(user_id)
            if name == "predict":
                return await self.prediction_orch.predict(sym, tf)
            if name == "risk":
                return await self.risk_orch.evaluate(sym, tf)
            if name == "explain":
                return await self.explanation_orch.explain(sym, tf)
            return None
        except Exception as e:
            return {"error": str(e)}

    # ── Helpers ────────────────────────────────────────────────

    @staticmethod
    def _extract_symbol(msg: str) -> str:
        # Simple heuristic or regex
        match = re.search(r'\b([a-zA-Z]{3,5})\b', msg.upper())
        if match and match.group(1) not in ["BUY", "SELL", "WHAT", "HOW", "PRICE", "SHOW"]:
            return f"{match.group(1)}/USDT"
        return "HBAR/USDT"

    @staticmethod
    def _extract_timeframe(msg: str) -> str:
        if "4h" in msg: return "4h"
        if "1d" in msg: return "1d"
        return "1h"

    @staticmethod
    def _extract_amount(msg: str) -> float:
        match = re.search(r'\b(\d+(\.\d+)?)\b', msg)
        return float(match.group(1)) if match else 0.0

    async def _build_context(self, message: str, history: list) -> str:
        """Build context with market data injection for richer Ollama responses."""
        lines = []
        symbol = self._extract_symbol(message)
        timeframe = self._extract_timeframe(message)

        # Inject market context
        try:
            market = await self.market_repo.get_latest(symbol, timeframe)
            if market:
                price = market.get("close", 0)
                high = market.get("high")
                low = market.get("low")
                context = f"[Market] {symbol} {timeframe} close: ${price}"
                if high is not None and low is not None:
                    context += f" (H: ${high}, L: ${low})"
                lines.append(context)

            pred = await self.prediction_orch.ml_engine.get_latest_prediction(symbol, timeframe)
            if pred and pred.get("prediction"):
                lines.append(
                    f"[Prediction] {pred['prediction']} (confidence: {pred.get('confidence', 0):.0%})"
                )

            risk = await self.risk_repo.get_latest(symbol, timeframe)
            if risk and risk.get("risk_level"):
                lines.append(
                    f"[Risk] {risk.get('risk_level')} (score: {risk.get('risk_score', 0)})"
                )

        except Exception:
            pass  # Non-critical — continue without context

        recent = history[-4:] if len(history) > 4 else history
        for m in recent:
            lines.append(f'{m["role"]}: {m["content"]}')
        lines.append(f"user: {message}")
        return "\n".join(lines)

    @staticmethod
    def _format_tool_output(tool_name: str, output: dict) -> str:
        if not output: return "Done."
        
        if tool_name == "get_price":
            return f"💰 **{output.get('symbol')}**: ${output.get('price', 0):,.6f}"
            
        if tool_name in ["buy", "sell"]:
            action = "Bought" if tool_name == "buy" else "Sold"
            return (f"{'🟢' if tool_name=='buy' else '🔴'} **{action}** {output.get('amount')} {output.get('symbol')}\n"
                    f"Price: ${output.get('price', 0):,.6f}\n"
                    f"Total: ${output.get('total_cost', output.get('total_received', 0)):,.2f}")
                    
        if tool_name == "portfolio":
            bal = output.get('usdt_balance', 0)
            total = output.get('total_value', 0)
            base = f"👛 **Portfolio**\nTotal Value: **${total:,.2f}**\nUSDT: ${bal:,.2f}"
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
            emoji = "📈" if pred == "BULLISH" else "📉" if pred == "BEARISH" else "➡️"
            return f"{emoji} **Prediction: {pred}**\nConfidence: {conf:.1f}%"

        if tool_name == "risk":
            score = output.get('risk_score', 0)
            level = output.get('risk_level', 'unknown').upper()
            return f"🛡️ **Risk Level: {level}** (Score: {score:.1f}/100)"

        if tool_name == "explain":
            narrative = output.get('narrative', 'No explanation available.')
            return f"📊 **Market Analysis**\n\n{narrative}"

        return "Command completed."

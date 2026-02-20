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
import time
from datetime import datetime, timezone
from uuid import uuid4
from typing import List, Dict, Any, Optional, Tuple

from app.config import settings
from app.services.sandbox import SandboxService
from app.services.orchestrators import PredictionOrchestrator, RiskOrchestrator, ExplanationOrchestrator
from app.services.embedding import EmbeddingService
from app.services.vector_store import VectorStoreService
from app.services.rag_query import RAGQueryService
from app.services.rag_context_assembler import ContextAssembler
from app.services.intent_classifier import IntentClassifierService, UserIntent
from app.services.response_policies import get_response_policy
from app.repositories.market_data_repo import MarketDataRepository
from app.repositories.risk_signals_repo import RiskSignalsRepository
from app.repositories.user_memory_repo import UserMemoryRepository
from app.models.user_memory import SessionSummary, UserPreferences
from motor.motor_asyncio import AsyncIOMotorDatabase

logger = logging.getLogger(__name__)

# ── Ollama Prompt ──────────────────────────────────────────

IMPROVED_SYSTEM = """You are MarketMind, an AI trading copilot for HBAR/USDT on Hedera blockchain.

CONTEXT AVAILABLE:
- Real-time price data & technical indicators
- Historical patterns from similar market conditions
- ML predictions (bullish/neutral/bearish with confidence)
- Risk assessments (position sizing + risk score)
- On-chain and sentiment proxies when available

TOOLS AVAILABLE:
  get_price(symbol) - Current price
  buy(symbol, amount) - Execute trade (sandbox)
  sell(symbol, amount) - Execute trade (sandbox)
  portfolio() - Show holdings
  predict(symbol, timeframe) - ML prediction
  risk(symbol, timeframe) - Risk analysis
  explain(symbol, timeframe) - Detailed market analysis

OUTPUT RULES:
1) If you need a tool, output JSON on FIRST line exactly:
     TOOL:{"tool":"tool_name","args":{"symbol":"HBAR/USDT","timeframe":"1h"}}
2) Follow with 2-4 actionable sentences. Style: direct, practical, specific.
3) If you do not need a tool, answer directly.

STYLE:
- Start with one-line takeaway.
- Cite concrete evidence when possible (RSI/MACD/levels/patterns).
- Include risk/invalidation level when giving trade ideas.
- Be actionable with sizing guidance when appropriate.
- For greetings (hi/hello/hey), do NOT call tools.
- Avoid hype or unsupported claims.
"""


class ChatAgentService:
    def __init__(self, db: AsyncIOMotorDatabase):
        self.db = db
        self.chat_sessions = db.chat_sessions
        self.sandbox = SandboxService(db)
        self.prediction_orch = PredictionOrchestrator(db)
        self.risk_orch = RiskOrchestrator(db)
        self.explanation_orch = ExplanationOrchestrator(db)
        self.market_repo = MarketDataRepository(db)
        self.risk_repo = RiskSignalsRepository(db)
        self.ollama_url = settings.ollama_base_url
        self.ollama_model = settings.ollama_model
        self.ollama_enabled = settings.ollama_enabled
        self.embedding_service = EmbeddingService()
        self.user_memory = UserMemoryRepository(db)
        self.intent_classifier = IntentClassifierService(
            self.ollama_url,
            self.ollama_model,
            enabled=self.ollama_enabled,
        )
        self.vector_store = None
        self.rag_query_service = None
        self.context_assembler = ContextAssembler()
        try:
            self.vector_store = VectorStoreService()
            self.rag_query_service = RAGQueryService(self.vector_store, self.embedding_service)
        except Exception as exc:
            logger.warning("RAG services init failed: %s", exc)

    # ── Public ────────────────────────────────────────────────

    async def process_message(
        self,
        message: str,
        history: List[Dict[str, str]] | None = None,
        user_id: str = "default",
        session_id: str | None = None,
    ) -> Dict[str, Any]:
        if session_id is None:
            session_id = f"{user_id}_{int(time.time())}"

        if history is None:
            session = await self._load_conversation(user_id, session_id)
            history = session.get("messages", [])
        history = history or []
        user_profile = await self.user_memory.get_user_profile(user_id)
        cross_session = await self.user_memory.get_cross_session_summary(user_id)
        intent, intent_params = await self.intent_classifier.classify(message, history)
        response_policy = get_response_policy(intent, user_profile)
        await self._save_intent_to_session(user_id, session_id, intent.value)

        print(f"DEBUG: Processing message. Ollama enabled: {self.ollama_enabled}", flush=True)

        # 1. Try Ollama (Primary) - 100% local, no rate limits!
        if self.ollama_enabled:
            try:
                print("DEBUG: Calling _process_with_ollama...", flush=True)
                result = await self._process_with_ollama(
                    message,
                    history,
                    user_id,
                    intent=intent,
                    intent_params=intent_params,
                    user_profile=user_profile,
                    cross_session=cross_session,
                    response_policy=response_policy,
                )
            except Exception as e:
                if user_profile.use_strict_mode:
                    raise RuntimeError(f"Ollama failed in strict mode: {e}") from e
                logger.warning("Ollama failed/offline (%s). Falling back to local.", e)
                print(f"DEBUG: Ollama exception: {e}", flush=True)
                notice = (
                    f"⚠️ Ollama offline at {self.ollama_url}. "
                    "Using local fallback responses."
                )
                result = await self._process_locally(message, user_id, notice)
        else:
            if user_profile.use_strict_mode:
                raise RuntimeError(
                    f"Ollama disabled while strict mode is enabled for user={user_id}. "
                    "Enable Ollama or disable strict mode."
                )
            print("DEBUG: Using local fallback...", flush=True)
            notice = (
                f"⚠️ Ollama offline at {self.ollama_url}. "
                "Using local fallback responses."
            )
            result = await self._process_locally(message, user_id, notice)

        now = datetime.now(timezone.utc).isoformat()
        await self._save_message(
            user_id,
            session_id,
            {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now},
        )
        await self._auto_title_if_needed(user_id, session_id, message)
        await self._save_message(
            user_id,
            session_id,
            {
                "id": str(uuid4()),
                "role": "assistant",
                "content": result.get("response", ""),
                "tool": result.get("tool", "none"),
                "engine": result.get("engine"),
                "confidence": result.get("confidence"),
                "sources": result.get("sources", []),
                "timestamp": now,
            },
        )
        result["session_id"] = session_id
        result["intent"] = intent.value
        result["policy"] = response_policy

        session_for_summary = await self._load_conversation(user_id, session_id)
        if self._should_create_summary(session_for_summary):
            summary_text, topics = self._generate_session_summary(session_for_summary)
            await self.chat_sessions.update_one(
                {"user_id": user_id, "session_id": session_id},
                {"$set": {"summary": summary_text, "updated_at": datetime.now(timezone.utc)}},
            )
            await self.user_memory.create_session_summary(
                user_id,
                summary_text,
                topics,
                user_history={"message_count": len(session_for_summary.get("messages", []))},
            )
        return result

    # ── Ollama Logic ──────────────────────────────────────────

    async def _process_with_ollama(
        self,
        message: str,
        history: List[dict],
        user_id: str,
        intent: UserIntent,
        intent_params: Dict[str, Any],
        user_profile: UserPreferences,
        cross_session: SessionSummary | None,
        response_policy: Dict[str, Any],
    ) -> Dict[str, Any]:
        """
        Use local Ollama LLM for intelligent responses.
        
        Benefits of Ollama over cloud APIs:
        - ✅ 100% local & private (no data leaves your machine)
        - ✅ No API keys or rate limits
        - ✅ Fast responses (runs on your GPU/CPU)
        - ✅ Free forever
        - ✅ Multiple model options (llama, mistral, gemma, etc.)
        """
        if intent == UserIntent.SMALL_TALK or self._is_greeting_only(message):
            raw = await self._call_ollama(
                "You are a concise trading assistant. Reply naturally to the greeting in one short sentence. Do not call tools or output JSON.",
                f"user: {message}",
            )
            return {
                "response": self._sanitize_response_text(raw.strip() or "Hi! How can I help you with HBAR today?"),
                "tool": "none",
                "tool_output": None,
                "thought": f"Ollama ({self.ollama_model})",
                "engine": "ollama",
                "confidence": 0.8,
                "sources": ["greeting_response"],
                "has_data": False,
            }

        context = await self._build_context_with_memory(
            message=message,
            history=history,
            intent=intent,
            intent_params=intent_params,
            user_profile=user_profile,
            cross_session=cross_session,
            response_policy=response_policy,
        )
        sources = self._collect_sources_from_context(context)
        
        # Call local Ollama instance
        raw = await self._call_ollama(IMPROVED_SYSTEM, context)

        # Parse output (tool-call envelope or plain assistant text)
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
        else:
            parsed_block = self._extract_leading_tool_json_block(response_text)
            if parsed_block:
                tool_name, tool_args, response_text = parsed_block
            else:
            # Some models output raw JSON tool calls without the "TOOL:" prefix.
                first_newline = response_text.find("\n")
                first_line = response_text if first_newline == -1 else response_text[:first_newline].strip()
                parsed = self._try_parse_tool_json_line(first_line)
                if parsed:
                    tool_name, tool_args = parsed
                    response_text = "" if first_newline == -1 else response_text[first_newline + 1:].strip()

        # Execute tool
        tool_output = None
        if tool_name != "none":
            logger.info("🤖 Ollama Tool: %s %s", tool_name, tool_args)
            tool_output = await self._execute_tool(tool_name, tool_args, user_id)
            sources.append(f"tool_{tool_name}")
            
            # If LLM didn't provide text response, generate one
            if not response_text:
                response_text = self._format_tool_output(tool_name, tool_output)

        if not response_text:
            response_text = "I processed that for you."
        response_text = self._sanitize_response_text(response_text)
        confidence = self._calculate_confidence(message, tool_name, response_text, tool_output, sources)

        return {
            "response": response_text,
            "tool": tool_name,
            "tool_output": tool_output,
            "thought": f"Ollama ({self.ollama_model})",
            "engine": "ollama",
            "confidence": confidence,
            "sources": sources,
            "has_data": len(sources) > 0,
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
            "engine": "fallback",
            "confidence": 0.45,
            "sources": ["fallback_parser"],
            "has_data": bool(tool_output),
        }

    async def _load_conversation(self, user_id: str, session_id: str) -> dict:
        session = await self.chat_sessions.find_one({"user_id": user_id, "session_id": session_id})
        return session or {"messages": [], "user_id": user_id, "session_id": session_id}

    async def _save_message(self, user_id: str, session_id: str, message: dict) -> None:
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {
                "$push": {"messages": message},
                "$set": {
                    "user_id": user_id,
                    "session_id": session_id,
                    "updated_at": datetime.now(timezone.utc),
                },
                "$setOnInsert": {"created_at": datetime.now(timezone.utc)},
            },
            upsert=True,
        )

    async def _auto_title_if_needed(self, user_id: str, session_id: str, message: str) -> None:
        session = await self.chat_sessions.find_one(
            {"user_id": user_id, "session_id": session_id},
            {"title": 1},
        )
        current_title = (session or {}).get("title", "").strip()
        if current_title and current_title.lower() != "new chat":
            return
        title = self._generate_session_title(message)
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"title": title, "updated_at": datetime.now(timezone.utc)}},
            upsert=True,
        )

    @staticmethod
    def _generate_session_title(message: str) -> str:
        cleaned = re.sub(r"\s+", " ", (message or "").strip())
        if not cleaned:
            return "New chat"
        return cleaned[:60]

    async def list_sessions(self, user_id: str) -> list[dict]:
        sessions = await self.chat_sessions.find({"user_id": user_id}).to_list(200)
        def _updated_ts(session: dict) -> float:
            value = session.get("updated_at")
            if isinstance(value, datetime):
                return value.timestamp()
            return 0.0

        sessions.sort(
            key=lambda s: (
                0 if s.get("pinned") else 1,
                -_updated_ts(s),
            )
        )
        sessions = sessions[:50]
        out: list[dict] = []
        for s in sessions:
            messages = s.get("messages", [])
            title = s.get("title")
            first_user = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
            preview = messages[-1].get("content", "") if messages else ""
            out.append(
                {
                    "session_id": s.get("session_id"),
                    "title": title or (first_user[:40] if first_user else "New chat"),
                    "updated_at": s.get("updated_at"),
                    "preview": preview[:100],
                    "message_count": len(messages),
                    "pinned": bool(s.get("pinned", False)),
                    "summary": s.get("summary"),
                }
            )
        return out

    async def get_session(self, user_id: str, session_id: str) -> dict:
        session = await self._load_conversation(user_id, session_id)
        messages = session.get("messages", [])
        first_user = next((m.get("content", "") for m in messages if m.get("role") == "user"), "")
        return {
            "user_id": user_id,
            "session_id": session_id,
            "title": session.get("title") or (first_user[:40] if first_user else "New chat"),
            "updated_at": session.get("updated_at"),
            "pinned": bool(session.get("pinned", False)),
            "summary": session.get("summary"),
            "intent_history": session.get("intent_history", []),
            "messages": messages,
        }

    async def create_session(self, user_id: str, title: str | None = None) -> dict:
        session_id = f"{user_id}_{int(time.time())}_{uuid4().hex[:8]}"
        now = datetime.now(timezone.utc)
        doc = {
            "user_id": user_id,
            "session_id": session_id,
            "title": (title or "New chat").strip()[:80],
            "messages": [],
            "pinned": False,
            "summary": None,
            "intent_history": [],
            "created_at": now,
            "updated_at": now,
        }
        await self.chat_sessions.insert_one(doc)
        return {
            "user_id": user_id,
            "session_id": session_id,
            "title": doc["title"],
            "updated_at": now,
            "pinned": False,
        }

    async def rename_session(self, user_id: str, session_id: str, title: str) -> bool:
        result = await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"title": title.strip()[:80], "updated_at": datetime.now(timezone.utc)}},
        )
        return result.matched_count > 0

    async def delete_session(self, user_id: str, session_id: str) -> bool:
        result = await self.chat_sessions.delete_one({"user_id": user_id, "session_id": session_id})
        return result.deleted_count > 0

    async def set_session_pinned(self, user_id: str, session_id: str, pinned: bool) -> bool:
        result = await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {"$set": {"pinned": bool(pinned), "updated_at": datetime.now(timezone.utc)}},
        )
        return result.matched_count > 0

    async def delete_message(self, user_id: str, session_id: str, message_id: str) -> bool:
        result = await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {
                "$pull": {"messages": {"id": message_id}},
                "$set": {"updated_at": datetime.now(timezone.utc)},
            },
        )
        return result.matched_count > 0

    async def update_message(self, user_id: str, session_id: str, message_id: str, content: str) -> bool:
        # Update one embedded message content by id.
        result = await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id, "messages.id": message_id},
            {
                "$set": {
                    "messages.$.content": content,
                    "messages.$.edited": True,
                    "messages.$.edited_at": datetime.now(timezone.utc).isoformat(),
                    "updated_at": datetime.now(timezone.utc),
                }
            },
        )
        return result.matched_count > 0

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
            sym = (args.get("symbol", "HBAR/USDT") or "HBAR/USDT").upper().strip()
            if "/" not in sym:
                sym = f"{sym}/USDT"
            if sym not in {"HBAR/USDT", "BTC/USDT", "ETH/USDT"}:
                return {
                    "error": f"Symbol not supported: {sym}",
                    "suggestion": "Try HBAR/USDT, BTC/USDT, or ETH/USDT",
                }

            tf = (args.get("timeframe", "1h") or "1h").lower().strip()
            if tf not in {"1h", "4h", "1d"}:
                return {"error": f"Invalid timeframe: {tf}", "suggestion": "Use 1h, 4h, or 1d"}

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

            return {"error": f"Unknown tool: {name}"}
        except Exception as exc:
            logger.error("Tool execution error: %s", name, exc_info=True)
            return {"error": "Tool execution failed", "details": str(exc)[:100]}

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

    async def _build_context_with_memory(
        self,
        message: str,
        history: list,
        intent: UserIntent,
        intent_params: Dict[str, Any],
        user_profile: UserPreferences,
        cross_session: SessionSummary | None,
        response_policy: Dict[str, Any],
    ) -> str:
        memory_lines: list[str] = []
        memory_lines.append(
            f"[User Preferences] risk={user_profile.risk_tolerance}, "
            f"timeframe={user_profile.preferred_timeframe}, "
            f"max_position_pct={user_profile.position_size_max_pct}, "
            f"reasoning={user_profile.reasoning_depth}"
        )
        if user_profile.favorite_symbols:
            memory_lines.append(f"[Favorite Symbols] {', '.join(user_profile.favorite_symbols[:5])}")
        if cross_session is not None:
            memory_lines.append(f"[Cross Session Summary] {cross_session.summary}")
            if cross_session.key_topics:
                memory_lines.append(f"[Cross Session Topics] {', '.join(cross_session.key_topics[:8])}")

        memory_lines.append(f"[Intent] {intent.value}")
        if intent_params:
            memory_lines.append(f"[Intent Params] {json.dumps(intent_params)}")
        memory_lines.append(f"[Response Policy] {json.dumps(response_policy)}")

        base = await self._build_context(message, history)
        return "\n".join(memory_lines + [base])

    async def _save_intent_to_session(self, user_id: str, session_id: str, intent: str) -> None:
        await self.chat_sessions.update_one(
            {"user_id": user_id, "session_id": session_id},
            {
                "$push": {"intent_history": intent},
                "$set": {"updated_at": datetime.now(timezone.utc)},
            },
            upsert=True,
        )

    @staticmethod
    def _should_create_summary(session: dict) -> bool:
        messages = session.get("messages", []) if isinstance(session, dict) else []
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

    async def _build_context(self, message: str, history: list) -> str:
        """Build context with market data injection for richer Ollama responses."""
        lines = []
        symbol = self._extract_symbol(message)
        timeframe = self._extract_timeframe(message)

        # RAG retrieval: similar historical documents/patterns.
        if self.rag_query_service is not None:
            try:
                rag_docs = await self.rag_query_service.retrieve_documents(
                    query=message,
                    collection_name="predictions",
                    top_k=3,
                    filters={"symbol": symbol, "timeframe": timeframe},
                )
                if not rag_docs:
                    rag_docs = await self.rag_query_service.retrieve_documents(
                        query=message,
                        collection_name="historical_patterns",
                        top_k=3,
                        filters={"symbol": symbol},
                    )

                if rag_docs:
                    assembled = await self.context_assembler.assemble_context(rag_docs, max_tokens=400)
                    lines.append("[Historical Patterns]")
                    if assembled.get("context"):
                        lines.append(assembled["context"])
            except Exception as exc:
                logger.warning("RAG retrieval failed: %s", exc)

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

    @staticmethod
    def _sanitize_response_text(text: str) -> str:
        """Remove leaked tool-call lines from the assistant text."""
        if not text:
            return text
        lines = text.strip().splitlines()
        if not lines:
            return text

        first = lines[0].strip()
        if first.startswith("TOOL:"):
            lines = lines[1:]
        else:
            parsed = ChatAgentService._try_parse_tool_json_line(first)
            if parsed:
                lines = lines[1:]

        cleaned = "\n".join(lines).strip()
        parsed_block = ChatAgentService._extract_leading_tool_json_block(cleaned)
        if parsed_block:
            _, _, cleaned = parsed_block
        return cleaned.strip()

    @staticmethod
    def _extract_leading_tool_json_block(text: str) -> Tuple[str, Dict, str] | None:
        """Parse a JSON object at the beginning of text, including multi-line pretty JSON."""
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

    @staticmethod
    def _collect_sources_from_context(context: str) -> list[str]:
        sources: list[str] = []
        if "[Historical Patterns]" in context:
            sources.append("rag_history")
        if "[Market]" in context:
            sources.append("market_data")
        if "[Prediction]" in context:
            sources.append("ml_prediction")
        if "[Risk]" in context:
            sources.append("risk_engine")
        return sources

    @staticmethod
    def _calculate_confidence(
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
        if ChatAgentService._is_greeting_only(message):
            confidence = max(confidence, 0.8)
        return min(confidence, 0.95)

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

import asyncio
import json
import logging
from datetime import datetime, timezone
from typing import AsyncGenerator, Dict, Any, Tuple
from uuid import uuid4

from app.models.user_memory import SessionSummary, UserPreferences
from app.services.intent_classifier import UserIntent
from app.services.function_calling import FunctionCallingService
from app.services.gemini_handler import GeminiHandler
from app.services.semantic_cache import SemanticCache
from app.services.model_router import ModelRouter
from app.utils.performance_monitor import PerformanceMonitor
from app.utils.async_utils import safe_fire_and_forget

logger = logging.getLogger(__name__)

IMPROVED_SYSTEM = """You are MarketMind, a trading assistant focused on crypto markets and strategy education.
Always answer trading-related questions (market structure, indicators, risk, portfolio, entries/exits, psychology, and execution).
When live data or actions are needed, call a tool on line 1 using TOOL:{"tool":"name","args":{...}}.
If no tool is needed, answer directly in concise, practical language.
Available tools: get_price, buy, sell, portfolio, predict, risk, explain, build_strategy
"""

class ResponseGenerator:
    def __init__(
        self,
        gemini_handler: GeminiHandler,
        function_calling: FunctionCallingService,
        semantic_cache: SemanticCache,
        model_router: ModelRouter,
        tool_executor,
        session_manager,
    ):
        self.gemini_handler = gemini_handler
        self.function_calling = function_calling
        self.semantic_cache = semantic_cache
        self.model_router = model_router
        self.tool_executor = tool_executor
        self.session_manager = session_manager
        self.gemini_enabled = True

    async def generate_response_stream(
        self,
        message: str,
        user_id: str,
        session_id: str,
        intent: UserIntent,
        context: str,
        sources: list[str],
        source_details: list[dict],
        user_profile: UserPreferences,
    ) -> AsyncGenerator[Dict[str, Any], None]:
        
        allowed_tools = self.tool_executor.allowed_tools_for_intent(intent)
        selected_model = await self.model_router.route(intent, user_profile)

        explanation_level = getattr(user_profile, "explanation_level", "pro")
        if explanation_level == "beginner":
            style_suffix = (
                "\nIMPORTANT STYLE RULE: The user is a beginner. "
                "Explain everything in simple, everyday language. "
                "Avoid jargon — if you must use a technical term, define it immediately. "
                "Use analogies, short sentences, bullet points, and emojis to make concepts approachable. "
                "Structure answers step by step."
            )
        else:
            style_suffix = (
                "\nIMPORTANT STYLE RULE: The user is an experienced trader. "
                "Use precise technical language. Include exact indicator values, timeframes, "
                "support/resistance levels, and percentages. Be concise and data-driven."
            )

        system_prompt = (
            f"{IMPROVED_SYSTEM}\n"
            f"ALLOWED_TOOLS: {', '.join(allowed_tools) if allowed_tools else 'none'}\n"
            "If calling a tool, output TOOL:{\"tool\":\"name\",\"args\":{}} on line 1."
            f"{style_suffix}"
        )

        full_response = ""
        first_line_checked = False
        tool_name = "none"
        tool_args = {}
        tool_output = None

        if self.gemini_enabled:
            cached = await self.semantic_cache.check(message, intent.value)
            if cached:
                cached_resp = cached.get("response", "")
                yield {"type": "token", "content": cached_resp}
                yield {"type": "sources", "sources": cached.get("sources", ["cache"])}
                yield {"type": "source_details", "source_details": [{"type": "cache_hit", "content": f"Similarity: {cached.get('similarity', 0):.2f}"}]}
                yield {"type": "done", "session_id": session_id, "response": cached_resp}
                return

            stream_timer = PerformanceMonitor.start_timer()
            stream_error: str | None = None
            try:
                async for token in self.gemini_handler.stream(system_prompt, context, model=selected_model):
                    full_response += token

                    if not first_line_checked:
                        if "\n" in full_response:
                            first_line = full_response.split("\n", 1)[0].strip()
                            first_line_checked = True
                            if first_line.startswith("TOOL:"):
                                try:
                                    tool_name, tool_args = await self.function_calling.parse_and_validate(first_line)
                                    full_response = full_response.split("\n", 1)[1] if "\n" in full_response else ""
                                except Exception:
                                    tool_name = "none"
                            elif first_line.startswith("{"):
                                parsed = self._try_parse_tool_json_line(first_line)
                                if parsed:
                                    try:
                                        tool_name, tool_args = await self.function_calling.parse_and_validate(first_line)
                                        full_response = full_response.split("\n", 1)[1] if "\n" in full_response else ""
                                    except Exception:
                                        pass
                            if tool_name == "none":
                                yield {"type": "token", "content": full_response}
                        continue
                    else:
                        yield {"type": "token", "content": token}
            except Exception as exc:
                stream_error = type(exc).__name__
                yield {"type": "error", "message": f"Gemini error: {str(exc)[:200]}"}
                return
            finally:
                PerformanceMonitor.log_phase(
                    "gemini_inference_stream",
                    stream_timer,
                    result=full_response,
                    model=selected_model,
                    error=stream_error,
                )
        else:
            full_response = "Local fallback response (Gemini disabled)."
            yield {"type": "token", "content": full_response}

        if tool_name != "none":
            if not self.tool_executor.is_tool_allowed_for_intent(tool_name, intent):
                tool_name = "none"
            else:
                tool_output = await self.tool_executor.execute_tool(tool_name, tool_args, user_id, intent=intent)
                sources.append(f"tool_{tool_name}")
                tool_text = self._format_tool_output(tool_name, tool_output)
                yield {"type": "tool_result", "tool": tool_name, "output": tool_output, "formatted": tool_text}
                if not full_response.strip():
                    full_response = tool_text
                    yield {"type": "token", "content": tool_text}

        full_response = self._sanitize_response_text(full_response)
        yield {"type": "sources", "sources": sources}
        yield {"type": "source_details", "source_details": source_details}

        now = datetime.now(timezone.utc).isoformat()
        await self.session_manager.save_message(user_id, session_id, {"id": str(uuid4()), "role": "user", "content": message, "timestamp": now})
        await asyncio.gather(
            self.session_manager.save_message(user_id, session_id, {
                "id": str(uuid4()), "role": "assistant", "content": full_response,
                "tool": tool_name, "engine": "gemini", "sources": sources, "timestamp": now,
            }),
        )
        yield {"type": "done", "session_id": session_id, "response": full_response}
        
        if tool_name == "none" and not full_response.startswith("⚠️"):
            # Fire-and-forget semantic cache store
            safe_fire_and_forget(
                self.semantic_cache.store(message, intent.value, {
                    "response": full_response, "sources": sources, "source_details": source_details
                }),
                name="semantic_cache_store"
            )

    def _try_parse_tool_json_line(self, line: str) -> Tuple[str, Dict] | None:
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

    def _sanitize_response_text(self, text: str) -> str:
        if not text:
            return text
        lines = text.strip().splitlines()
        if not lines:
            return text

        first = lines[0].strip()
        if first.startswith("TOOL:"):
            lines = lines[1:]
        else:
            parsed = self._try_parse_tool_json_line(first)
            if parsed:
                lines = lines[1:]

        cleaned = "\n".join(lines).strip()
        return cleaned.strip()

    def _format_tool_output(self, tool_name: str, output: dict) -> str:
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

        if tool_name == "build_strategy":
            if "error" in output:
                return f"❌ **Strategy Creation Failed**\n{output.get('suggestion', output.get('error', 'Unknown error'))}"
            
            strat_id = output.get("strategy_id")
            details = output.get("details", {})
            name = details.get("name", "New Strategy")
            symbol = details.get("symbol", "N/A")
            conditions = details.get("entry_conditions", [])
            cond_str = "\n".join(f"• {c.get('indicator', '').upper()} {c.get('operator')} {c.get('value')}" for c in conditions) if conditions else "• Custom logic"
            
            return (
                f"🛠️ **Strategy Created Successfully!**\n"
                f"**Name:** {name}\n"
                f"**Asset:** {symbol}\n"
                f"**Entry Rules:**\n{cond_str}\n\n"
                f"[🔗 Configure Strategy](/strategies/{strat_id})"
            )

        return "Command completed."

import logging
from typing import Any, Dict

from app.services.intent_classifier import UserIntent
from app.services.sandbox import SandboxService
from app.services.orchestrators import (
    PredictionOrchestrator,
    RiskOrchestrator,
    ExplanationOrchestrator,
)

logger = logging.getLogger(__name__)


class ToolExecutionOrchestrator:
    """Handles the execution of tools for the Chat Agent."""

    def __init__(
        self,
        sandbox_service: SandboxService,
        prediction_orch: PredictionOrchestrator,
        risk_orch: RiskOrchestrator,
        explanation_orch: ExplanationOrchestrator,
    ):
        self.sandbox = sandbox_service
        self.prediction_orch = prediction_orch
        self.risk_orch = risk_orch
        self.explanation_orch = explanation_orch

    async def execute_tool(
        self,
        name: str,
        args: Dict,
        user_id: str,
    ) -> Any:
        """Executes the requested tool and returns the raw output dict."""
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
                    
                    # PHASE 2: IMPLEMENT HUMAN-IN-THE-LOOP HERE
                    # For now, executing directly as it was in the original code, 
                    # but we are decoupled for the next refactoring step.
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

    def format_tool_output(self, tool_name: str, output: dict) -> str:
        """Formats the raw JSON tool output into a readable string response."""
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

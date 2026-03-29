"""
Formatting Utilities Module - Part of Chat Agent Refactoring.

This module handles all response formatting, tool output formatting,
and text processing utilities.

Responsibilities:
- Format tool outputs for display
- Format responses with emojis and styling
- Calculate confidence scores
- Clean and normalize text
- Generate structured responses
"""

import logging
from typing import Dict, Any, Optional, List
from datetime import datetime
import re

logger = logging.getLogger(__name__)


class ResponseFormatter:
    """Handles formatting of LLM and tool responses."""
    
    # Emoji mappings for verdicts
    VERDICT_EMOJI = {
        "bullish": "🟢",
        "bearish": "🔴",
        "neutral": "🟡",
        "good": "🟢",
        "bad": "🔴",
        "wait": "🟡",
        "risky": "🔴",
        "safe": "🟢",
    }
    
    @staticmethod
    def format_tool_output(tool_name: str, output: dict) -> str:
        """
        Format tool output for display.
        
        Args:
            tool_name: Name of the tool that was executed
            output: Raw output from the tool
            
        Returns:
            Formatted string for display
        """
        if not output:
            return "Done."
        
        # Tool-specific formatting
        if tool_name == "get_price":
            return ResponseFormatter._format_price(output)
            
        elif tool_name in ["buy", "sell"]:
            return ResponseFormatter._format_trade(output, tool_name)
            
        elif tool_name == "portfolio":
            return ResponseFormatter._format_portfolio(output)
            
        elif tool_name == "predict":
            return ResponseFormatter._format_prediction(output)
            
        elif tool_name == "risk":
            return ResponseFormatter._format_risk(output)
            
        elif tool_name == "explain":
            return ResponseFormatter._format_explanation(output)
        
        return "Command completed."
    
    @staticmethod
    def _format_price(output: dict) -> str:
        """Format price output."""
        symbol = output.get('symbol', 'Unknown')
        price = output.get('price', 0)
        
        return f"💰 **{symbol}**: ${price:,.6f}"
    
    @staticmethod
    def _format_trade(output: dict, tool_name: str) -> str:
        """Format trade output."""
        action = "Bought" if tool_name == "buy" else "Sold"
        emoji = "🟢" if tool_name == "buy" else "🔴"
        
        amount = output.get('amount', 0)
        symbol = output.get('symbol', 'Unknown')
        price = output.get('price', 0)
        total = output.get('total_cost', output.get('total_received', 0))
        
        return (
            f"{emoji} **{action}** {amount} {symbol}\n"
            f"Price: ${price:,.6f}\n"
            f"Total: ${total:,.2f}"
        )
    
    @staticmethod
    def _format_portfolio(output: dict) -> str:
        """Format portfolio output."""
        usdt_balance = output.get('usdt_balance', 0)
        total_value = output.get('total_value', 0)
        
        lines = [
            f"👛 **Portfolio**",
            f"Total Value: **${total_value:,.2f}**",
            f"USDT: ${usdt_balance:,.2f}",
        ]
        
        positions = output.get('positions', {})
        if positions:
            lines.append("")
            lines.append("**Positions:**")
            for symbol, data in positions.items():
                if data.get('amount', 0) > 0:
                    amount = data['amount']
                    value = data['current_value']
                    lines.append(f"• {symbol}: {amount:.2f} (${value:.2f})")
        
        return "\n".join(lines)
    
    @staticmethod
    def _format_prediction(output: dict) -> str:
        """Format prediction output."""
        pred = output.get('prediction', 'neutral').upper()
        conf = output.get('confidence', 0) * 100
        
        emoji = "📈" if pred == "BULLISH" else "📉" if pred == "BEARISH" else "➡️"
        
        return f"{emoji} **Prediction: {pred}**\nConfidence: {conf:.1f}%"
    
    @staticmethod
    def _format_risk(output: dict) -> str:
        """Format risk analysis output."""
        score = output.get('risk_score', 0)
        level = output.get('risk_level', 'unknown').upper()
        
        return f"🛡️ **Risk Level: {level}** (Score: {score:.1f}/100)"
    
    @staticmethod
    def _format_explanation(output: dict) -> str:
        """Format market explanation output."""
        # If the orchestrator already provided a narrative, use it
        narrative = output.get('narrative')
        if narrative:
            return f"📊 **Market Analysis**\n\n{narrative}"

        # Build a narrative from the structured data
        symbol = output.get('symbol', 'Unknown')
        prediction = output.get('prediction', '')
        confidence = output.get('confidence', 0)
        features = output.get('feature_importances') or output.get('features') or []
        status = output.get('status', '')

        if status == 'no_prediction':
            return f"📊 **Market Analysis** — {symbol}\n\nNo prediction data available yet. Run a prediction first."

        if status == 'error':
            return f"📊 **Market Analysis** — {symbol}\n\n⚠️ {output.get('message', 'Explanation service error.')}"

        lines = [f"📊 **Market Analysis** — {symbol}"]

        if prediction:
            emoji = "📈" if prediction.lower() == "bullish" else "📉" if prediction.lower() == "bearish" else "➡️"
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
    
    @staticmethod
    def format_response_with_sources(response: str, sources: List[str]) -> str:
        """
        Format response with source attribution.
        
        Args:
            response: Main response text
            sources: List of source identifiers
            
        Returns:
            Formatted response with sources
        """
        if not sources:
            return response
        
        source_labels = {
            "greeting_response": "✅ Generated from greeting",
            "fallback_parser": "📝 Generated from local parser",
            "rag_history": "📚 Based on previous conversation",
            "market_data": "📊 Using live market data",
            "ml_prediction": "🤖 AI prediction",
            "risk_engine": "🛡️ Risk analysis",
        }
        
        lines = [response, "", "---"]
        for source in sources:
            label = source_labels.get(source, source)
            lines.append(f"_{label}_")
        
        return "\n".join(lines)
    
    @staticmethod
    def add_verdict_emoji(text: str, verdict: str) -> str:
        """
        Add verdict emoji to response.
        
        Args:
            text: Response text
            verdict: Verdict string (bullish, bearish, neutral, etc.)
            
        Returns:
            Text with verdict emoji appended
        """
        emoji = ResponseFormatter.VERDICT_EMOJI.get(verdict.lower(), "")
        if emoji:
            return f"{text} {emoji}"
        return text


class ConfidenceCalculator:
    """Calculates confidence scores for responses."""
    
    @staticmethod
    def calculate_confidence(
        message: str,
        tool_name: str,
        response: str,
        tool_output: Any,
        sources: list,
    ) -> float:
        """
        Calculate confidence score for a response.
        
        Args:
            message: Original user message
            tool_name: Tool that was called (or "none")
            response: Generated response
            tool_output: Output from tool execution
            sources: List of sources used
            
        Returns:
            Confidence score between 0 and 1
        """
        confidence = 0.6
        
        # Tool execution success
        if tool_name != "none" and isinstance(tool_output, dict):
            if not tool_output.get("error"):
                confidence += 0.2
        
        # Multiple sources
        if len(sources) >= 2:
            confidence += 0.15
        
        # RAG history used
        if "rag_history" in sources:
            confidence += 0.05
        
        # Substantial response
        if response and len(response) > 100:
            confidence += 0.05
        
        # Greeting detection
        if ConfidenceCalculator._is_greeting_only(message):
            confidence = max(confidence, 0.8)
        
        return min(confidence, 0.95)
    
    @staticmethod
    def _is_greeting_only(message: str) -> bool:
        """Check if message is only a greeting."""
        normalized = re.sub(r"[^a-zA-Z ]+", " ", (message or "").lower()).strip()
        return normalized in {"hi", "hello", "hey", "yo", "salut", "bonjour", "bonsoir"}


class TextCleaner:
    """Utilities for cleaning and normalizing text."""
    
    @staticmethod
    def clean_response_text(text: str) -> str:
        """
        Clean response text for display.
        
        Args:
            text: Raw response text
            
        Returns:
            Cleaned text
        """
        if not text:
            return ""
        
        # Remove excessive whitespace
        lines = [line.strip() for line in text.split('\n')]
        lines = [line for line in lines if line]  # Remove empty lines
        text = '\n'.join(lines)
        
        # Remove excessive repeated characters
        text = re.sub(r'(.)\1{3,}', r'\1\1', text)
        
        return text.strip()
    
    @staticmethod
    def truncate_text(text: str, max_length: int = 500) -> str:
        """
        Truncate text to maximum length.
        
        Args:
            text: Text to truncate
            max_length: Maximum length
            
        Returns:
            Truncated text with ellipsis if needed
        """
        if not text or len(text) <= max_length:
            return text
        
        return text[:max_length-3] + "..."
    
    @staticmethod
    def extract_json_from_text(text: str) -> Optional[dict]:
        """
        Extract JSON object from text.
        
        Args:
            text: Text potentially containing JSON
            
        Returns:
            Parsed JSON or None
        """
        import json
        
        if not text:
            return None
        
        # Try to find JSON block
        try:
            # Look for {...}
            match = re.search(r'\{[^{}]*\}', text, re.DOTALL)
            if match:
                return json.loads(match.group(0))
        except (json.JSONDecodeError, AttributeError):
            pass
        
        return None


class ResponseBuilder:
    """Builds structured responses."""
    
    @staticmethod
    def build_error_response(error_message: str, tool: str = "none") -> Dict[str, Any]:
        """Build error response."""
        return {
            "response": f"❌ {error_message}",
            "tool": tool,
            "confidence": 0.0,
            "error": True,
        }
    
    @staticmethod
    def build_success_response(
        response: str,
        tool: str,
        tool_output: Optional[Dict] = None,
        sources: Optional[List[str]] = None,
    ) -> Dict[str, Any]:
        """Build success response."""
        return {
            "response": response,
            "tool": tool,
            "confidence": 0.8,
            "tool_output": tool_output,
            "sources": sources or [],
        }
    
    @staticmethod
    def build_streaming_chunk(
        content: str,
        chunk_type: str = "text",
        metadata: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Build streaming response chunk."""
        chunk = {
            "type": chunk_type,
            "content": content,
        }
        if metadata:
            chunk["metadata"] = metadata
        return chunk

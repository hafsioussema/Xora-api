"""
Tool Call Parser Module - Part of Chat Agent Refactoring.

This module is responsible for parsing and extracting tool calls from LLM responses.
It handles JSON extraction, validation, and fallback parsing mechanisms.

Responsibilities:
- Parse JSON tool calls from LLM responses
- Validate tool call format and arguments
- Handle multi-line JSON blocks
- Extract tool calls from various formats
"""

import json
import re
import structlog
from typing import Tuple, Dict, Any, Optional

logger = structlog.get_logger(__name__)


class ToolCallParser:
    """Handles parsing and extraction of tool calls from LLM responses."""
    
    # Patterns for detecting tool calls in various formats
    TOOL_CALL_PATTERNS = [
        r'TOOL:\s*(\{[^}]+\})',  # TOOL:{"tool":"name","args":{...}}
        r'<tool_call>\s*(\{[^}]+\})',  # <tool_call>{...}
        r'"tool"\s*:\s*"([^"]+)"',  # JSON with tool field
    ]
    
    @staticmethod
    def extract_tool_call(text: str) -> Tuple[str, Dict[str, Any], str] | None:
        """
        Extract tool call from text response.
        
        Returns:
            Tuple of (tool_name, args, remaining_text) or None if no tool call found
        """
        if not text:
            return None
            
        # Try JSON block extraction first (most reliable)
        result = ToolCallParser._extract_leading_tool_json_block(text)
        if result:
            return result
            
        # Try pattern-based extraction as fallback
        return ToolCallParser._extract_pattern_based(text)
    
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
    defased(text: str _extract_pattern_b) -> Tuple[str, Dict[str, Any], str] | None:
        """Extract tool call using regex patterns."""
        for pattern in ToolCallParser.TOOL_CALL_PATTERNS:
            match = re.search(pattern, text, re.IGNORECASE | re.DOTALL)
            if match:
                try:
                    # Handle TOOL: prefix
                    json_str = match.group(1) if match.lastindex else match.group(0)
                    # Remove TOOL: prefix if present
                    json_str = re.sub(r'^(TOOL:|tool_call>:)\s*', '', json_str.strip())
                    
                    obj = json.loads(json_str)
                    if isinstance(obj, dict) and "tool" in obj:
                        tool_name = obj.get("tool")
                        args = obj.get("args", {})
                        
                        # Return remaining text after the match
                        remaining = text[:match.start()] + text[match.end():]
                        return tool_name, args, remaining.strip()
                except (json.JSONDecodeError, AttributeError) as e:
                    logger.debug(f"Pattern extraction failed: {e}")
                    continue
        return None
    
    @staticmethod
    def parse_tool_arguments(tool_name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        """
        Parse and validate tool arguments based on tool type.
        
        Args:
            tool_name: Name of the tool
            args: Raw arguments from the LLM
            
        Returns:
            Validated and normalized arguments
        """
        validated = {}
        
        # Common argument validation
        if "symbol" in args:
            symbol = args["symbol"]
            # Normalize symbol to uppercase
            validated["symbol"] = symbol.upper().replace('/', '') if isinstance(symbol, str) else symbol
            
        if "amount" in args:
            try:
                validated["amount"] = float(args["amount"])
            except (ValueError, TypeError):
                validated["amount"] = args["amount"]
        
        # Tool-specific validation
        if tool_name in ["buy", "sell"]:
            if "quantity" in args:
                validated["quantity"] = float(args["quantity"])
            if "symbol" not in validated and "coin" in args:
                validated["symbol"] = args["coin"].upper().replace('/', '')
                
        elif tool_name == "get_price":
            if "pair" in args:
                validated["symbol"] = args["pair"].upper().replace('/', '')
                
        elif tool_name in ["predict", "risk", "explain"]:
            if "symbol" not in validated and "coin" in args:
                validated["symbol"] = args["coin"].upper().replace('/', '')
        
        return validated
    
    @staticmethod
    def clean_llm_response(raw_response: str) -> str:
        """
        Clean LLM response by removing tool call artifacts.
        
        Args:
            raw_response: Raw response from LLM
            
        Returns:
            Cleaned response text
        """
        if not raw_response:
            return ""
            
        lines = raw_response.split('\n')
        
        # Remove first line if it's just TOOL:...
        if lines:
            first_line = lines[0].strip()
            if first_line.startswith('TOOL:') or first_line.startswith('tool:'):
                lines = lines[1:]

        cleaned = "\n".join(lines).strip()
        
        # Try to extract JSON block and get remaining text
        parsed_block = ToolCallParser._extract_leading_tool_json_block(cleaned)
        if parsed_block:
            _, _, cleaned = parsed_block
            
        return cleaned.strip()
    
    @staticmethod
    def is_valid_tool_name(tool_name: str, valid_tools: list[str]) -> bool:
        """
        Check if tool name is valid.
        
        Args:
            tool_name: Tool name to validate
            valid_tools: List of valid tool names
            
        Returns:
            True if tool name is valid
        """
        return tool_name in valid_tools if tool_name else False


# Valid tool names for reference
VALID_TOOL_NAMES = [
    "get_price",
    "buy", 
    "sell",
    "portfolio",
    "predict",
    "risk",
    "explain",
    "none"
]

"""
Chat Agent Modules - Refactored Submodules.

This package contains modular components extracted from the monolithic chat_agent.py
for improved maintainability, testability, and code organization.

Modules:
- tool_call_parser: Parses and extracts tool calls from LLM responses
- context_manager: Builds and manages context for LLM interactions  
- fallback_heuristics: Provides keyword-based fallback when LLM is unavailable
- formatting_utils: Formats responses, tool outputs, and calculates confidence

Usage:
    from app.services.chat_agent_modules import (
        ToolCallParser,
        ContextManager,
        FallbackHeuristics,
        ResponseFormatter,
    )
"""

from app.services.chat_agent_modules.tool_call_parser import (
    ToolCallParser,
    VALID_TOOL_NAMES,
)

from app.services.chat_agent_modules.context_manager import (
    ContextManager,
    ContextBuilder,
)

from app.services.chat_agent_modules.fallback_heuristics import (
    FallbackHeuristics,
    KeywordDetector,
)

from app.services.chat_agent_modules.formatting_utils import (
    ResponseFormatter,
    ConfidenceCalculator,
    TextCleaner,
    ResponseBuilder,
)

__all__ = [
    # Tool call parser
    "ToolCallParser",
    "VALID_TOOL_NAMES",
    
    # Context manager
    "ContextManager",
    "ContextBuilder",
    
    # Fallback heuristics
    "FallbackHeuristics",
    "KeywordDetector",
    
    # Formatting utilities
    "ResponseFormatter",
    "ConfidenceCalculator",
    "TextCleaner",
    "ResponseBuilder",
]

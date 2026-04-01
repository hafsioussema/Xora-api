from enum import Enum
from typing import Any, Dict

from app.models.user_memory import UserPreferences
from app.services.intent_classifier import UserIntent


class ResponseStyle(str, Enum):
    CONCISE = "concise"
    BALANCED = "balanced"
    DEEP = "deep"


BASE_POLICIES: Dict[UserIntent, Dict[str, Any]] = {
    UserIntent.SMALL_TALK: {
        "max_length": 50,
        "include_tool": False,
        "include_data": False,
        "tone": "friendly",
    },
    UserIntent.MARKET_ANALYSIS: {
        "max_length": 300,
        "include_tool": "maybe",
        "include_data": True,
        "format": "trend + momentum + risk + action",
        "tone": "analytical",
    },
    UserIntent.TRADE_EXECUTION: {
        "max_length": 150,
        "include_tool": True,
        "include_data": True,
        "format": "confirmation + price + risk + next_step",
        "tone": "confident",
        "requires_confirmation": True,
    },
    UserIntent.EDUCATION: {
        "max_length": 500,
        "include_tool": False,
        "include_data": True,
        "format": "definition + example + market_context",
        "tone": "educational",
    },
    UserIntent.PORTFOLIO_CHECK: {
        "max_length": 180,
        "include_tool": True,
        "include_data": True,
        "tone": "analytical",
    },
    UserIntent.RISK_CHECK: {
        "max_length": 220,
        "include_tool": True,
        "include_data": True,
        "tone": "analytical",
    },
    UserIntent.CLARIFICATION: {
        "max_length": 120,
        "include_tool": False,
        "include_data": False,
        "tone": "neutral",
    },
}


def get_response_policy(intent: UserIntent, user_preferences: UserPreferences) -> Dict[str, Any]:
    policy = dict(BASE_POLICIES.get(intent, BASE_POLICIES[UserIntent.MARKET_ANALYSIS]))
    depth = (user_preferences.reasoning_depth or "balanced").lower()
    if depth == ResponseStyle.CONCISE.value:
        policy["max_length"] = int(policy["max_length"] * 0.5)
    elif depth == ResponseStyle.DEEP.value:
        policy["max_length"] = int(policy["max_length"] * 1.5)
    return policy

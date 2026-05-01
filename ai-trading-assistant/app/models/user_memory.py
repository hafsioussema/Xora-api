from datetime import datetime
from typing import List, Optional

from pydantic import BaseModel, Field


class UserPreferences(BaseModel):
    """Persistent user settings."""

    user_id: str
    risk_tolerance: str = "balanced"  # conservative | balanced | aggressive
    favorite_symbols: List[str] = Field(default_factory=lambda: ["HBAR/USDT"])
    preferred_timeframe: str = "1h"
    position_size_max_pct: float = 5.0
    stop_loss_pct: float = 2.0
    preferred_language: str = "en"
    use_strict_mode: bool = False
    reasoning_depth: str = "balanced"  # concise | balanced | deep
    explanation_level: str = "pro"  # beginner | pro


class ChatSessionModel(BaseModel):
    """Individual chat session."""

    user_id: str
    session_id: str
    created_at: datetime
    updated_at: datetime
    messages: List[dict] = Field(default_factory=list)
    summary: Optional[str] = None
    intent_history: List[str] = Field(default_factory=list)


class SessionSummary(BaseModel):
    """Cross-session memory."""

    user_id: str
    summary: str
    key_topics: List[str] = Field(default_factory=list)
    user_history: dict = Field(default_factory=dict)
    updated_at: datetime

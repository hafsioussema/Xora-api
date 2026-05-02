import re
from typing import Dict, Any

from app.services.intent_classifier import UserIntent
from .utils import INTENT_CONFIDENCE_THRESHOLD


class ChatAgentGuardsMixin:
    """Contains logic for intent safety, execution guards, and handling ambiguous requests."""

    @staticmethod
    def _intent_bucket(intent: UserIntent) -> str:
        if intent == UserIntent.SMALL_TALK:
            return "small-talk"
        if intent in {UserIntent.TRADE_EXECUTION}:
            return "action"
        if intent in {UserIntent.PORTFOLIO_CHECK, UserIntent.RISK_CHECK}:
            return "data_lookup"
        if intent in {UserIntent.MARKET_ANALYSIS, UserIntent.EDUCATION}:
            return "analysis"
        return "analysis"

    @staticmethod
    def _intent_confidence(intent_params: Dict[str, Any]) -> float:
        raw = intent_params.get("confidence", 0.5) if isinstance(intent_params, dict) else 0.5
        try:
            value = float(raw)
        except (TypeError, ValueError):
            value = 0.5
        return max(0.0, min(1.0, value))

    @classmethod
    def _is_ambiguous_intent(cls, intent: UserIntent, confidence: float, intent_params: Dict[str, Any]) -> bool:
        if intent == UserIntent.CLARIFICATION:
            return True
        if isinstance(intent_params, dict) and bool(intent_params.get("ambiguous")):
            return True
        return confidence < INTENT_CONFIDENCE_THRESHOLD

    @classmethod
    def _is_execution_intent(cls, intent: UserIntent, message: str) -> bool:
        if intent == UserIntent.TRADE_EXECUTION:
            return True
        return cls._looks_like_trade_execution_request(message)

    @staticmethod
    def _looks_like_trade_execution_request(message: str) -> bool:
        msg = (message or "").lower().strip()
        if not msg:
            return False
        has_trade_word = any(w in msg for w in ["buy", "sell", "long", "short", "purchase", "dump"])
        if not has_trade_word:
            return False
        return (
            bool(re.match(r"^(please\s+)?(buy|sell|long|short|purchase)\b", msg))
            or any(p in msg for p in ["place order", "execute", "open position", "close position", "market buy", "market sell"])
        )

    def _format_uncertain_intent_response(self, message: str, confidence: float) -> str:
        symbol = self._extract_symbol(message)
        timeframe = self._extract_timeframe(message)
        return (
            "Je ne suis pas sûr de votre intention.\n\n"
            f"Confiance de classification: {confidence:.0%}.\n"
            "Pour éviter une mauvaise action, je n'exécute aucun outil pour l'instant.\n\n"
            "Précisez votre demande avec un format explicite:\n"
            f"- Analysis: 'Analyse {symbol} en {timeframe}'\n"
            f"- Data lookup: 'Donne le prix de {symbol}'\n"
            "- Small talk: 'Bonjour'"
        )

    def _format_execution_confirmation_required(self, message: str, confidence: float) -> str:
        symbol = self._extract_symbol(message)
        timeframe = self._extract_timeframe(message)
        return (
            "Intent d'exécution détecté. Confirmation explicite requise.\n\n"
            f"Confiance intent action: {confidence:.0%}.\n"
            "Je n'exécute aucune action automatiquement depuis le chat.\n"
            "Répondez avec une demande claire d'analyse ou utilisez le Sandbox pour confirmer l'ordre.\n\n"
            f"Suggestion: 'Analyse setup {symbol} ({timeframe}) avec niveaux d'entrée/sortie et risque'."
        )

    def _format_trade_execution_refusal(self, message: str) -> str:
        symbol = self._extract_symbol(message)
        timeframe = self._extract_timeframe(message)
        return (
            "I do not execute buy or sell orders in chat.\n\n"
            f"If you want, I can still help analyze **{symbol}** on **{timeframe}**:\n"
            "1. whether the setup looks bullish, bearish, or neutral\n"
            "2. key risk levels, invalidation, and volatility\n"
            "3. possible entries, exits, and position-sizing considerations"
        )

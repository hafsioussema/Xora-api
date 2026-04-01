"""
Fallback Heuristics Module - Part of Chat Agent Refactoring.

This module provides fallback responses when the LLM is unavailable.
It uses keyword-based parsing to generate appropriate responses.

Responsibilities:
- Detect user intent via keywords when LLM is unavailable
- Generate fallback responses for common queries
- Route to appropriate tools based on keywords
- Provide graceful degradation
"""

import re
import logging
from typing import Optional, Dict, Any, Tuple
from datetime import datetime
import random

logger = logging.getLogger(__name__)


class FallbackHeuristics:
    """Handles fallback responses when LLM is unavailable."""
    
    # Keyword patterns for intent detection
    INTENT_PATTERNS = {
        "greeting": [
            r"^(hi|hello|hey|yo|hiya|howdy|sup|what'?s up|good morning|good afternoon|good evening|salut|bonjour|bonsoir)$",
            r"^hey there$",
        ],
        "get_price": [
            r"(what'?s the price|price of|current price|price for|how much is|trading at|worth|value of)\s+(.+?)(?:\s+price|\s+now)?",
            r"(.+?)\s+(?:price|value|trading at|worth)",
            r"(?:hb|hbar|bitcoin|btc|ethereum|eth|solana|sol)\s+price",
            r"price",
        ],
        "buy": [
            r"(?:buy|purchase|get|acquire|long)\s+(?:me\s+)?(\d+)?\s*(\w+)",
            r"(?:i want to buy|i'?ll buy|buy some|buy \w+)",
        ],
        "sell": [
            r"(?:sell|sell\s*off|liquidate|sell\s+my|short)\s+(?:me\s+)?(\d+)?\s*(\w+)",
            r"(?:i want to sell|i'?ll sell|sell some)",
        ],
        "portfolio": [
            r"(?:portfolio|holdings|positions|what do i have|my assets|my coins|my tokens)",
            r"(?:how much.*(?:have|own)|what.*(?:own|holding))",
            r"(?:show.*portfolio|portfolio.*show)",
        ],
        "predict": [
            r"(?:predict|forecast|will.*(?:go|rise|fall|up|down)|going.*(?:up|down)|next.*(?:trend|move)|look.*(?:like|ahead))",
            r"(?:ai.*prediction|technical.*analysis|what.*(?:think|expect))",
        ],
        "risk": [
            r"(?:risk|risky|safe|danger|dangerous|secure|vulnerability|vulnerabilities|exploit|exploits|audit)",
            r"(?:is.*(?:safe|risky)|should.*(?:buy|sell|hold|worried))",
        ],
        "explain": [
            r"(?:explain|what is|what'?s|how does|meaning|definition|tell me about|describe)",
            r"(?:market.*condition|market.*analysis|what.*(?:happening|going on))",
        ],
    }
    
    # Response templates
    GREETING_RESPONSES = [
        "👋 Hey there! I'm MarketMind, your crypto trading assistant. Ask me anything about HBAR or other cryptocurrencies!",
        "🌟 Hello! I can help you check prices, analyze markets, or manage your portfolio. What would you like to do?",
        "🤖 Hi! I'm here to help with your trading. I can check prices, run predictions, or explain market conditions.",
    ]
    
    FALLBACK_RESPONSES = {
        "get_price": {
            "hb": "💰 HBAR is currently trading at ${price}. Would you like more details or want to make a trade?",
            "btc": "₿ Bitcoin (BTC) is currently at ${price}. Let me know if you'd like more info!",
            "eth": "Ξ Ethereum (ETH) is currently at ${price}. What would you like to know?",
            "default": "I can check the current price for you. Which crypto would you like to know about?",
        },
        "buy": "🟢 I can help you buy crypto! Please specify the amount and which coin you'd like to purchase.",
        "sell": "🔴 I can help you sell! Please tell me how much and which coin you'd like to sell.",
        "portfolio": "📊 Let me check your portfolio holdings...",
        "predict": "📈 I'm analyzing the market... I can provide predictions based on technical indicators.",
        "risk": "🛡️ I can analyze the risk level. Which crypto would you like me to check?",
        "explain": "📊 I can explain market conditions. What specific aspect would you like to understand better?",
    }
    
    @staticmethod
    def detect_intent(message: str) -> Tuple[Optional[str], Dict[str, Any]]:
        """
        Detect user intent from message using keyword matching.
        
        Args:
            message: User's message
            
        Returns:
            Tuple of (intent_name, extracted_args)
        """
        if not message:
            return None, {}
            
        normalized = message.lower().strip()
        
        # Check for greeting first (highest priority for simple messages)
        if FallbackHeuristics._matches_pattern(normalized, "greeting"):
            return "greeting", {}
        
        # Check other intents
        for intent_name, patterns in FallbackHeuristics.INTENT_PATTERNS.items():
            if intent_name == "greeting":
                continue
            if FallbackHeuristics._matches_patterns(normalized, patterns):
                args = FallbackHeuristics._extract_args(normalized, intent_name)
                return intent_name, args
        
        return None, {}
    
    @staticmethod
    def _matches_pattern(text: str, pattern: str) -> bool:
        """Check if text matches a single pattern."""
        try:
            return bool(re.search(pattern, text, re.IGNORECASE))
        except re.error:
            return False
    
    @staticmethod
    def _matches_patterns(text: str, patterns: list) -> bool:
        """Check if text matches any of the patterns."""
        return any(FallbackHeuristics._matches_pattern(text, p) for p in patterns)
    
    @staticmethod
    def _extract_args(text: str, intent: str) -> Dict[str, Any]:
        """Extract arguments based on intent."""
        args = {}
        
        # Extract symbol/coin
        coin_patterns = [
            r"(?:hb|hbar)(?:usdt|usd)?",
            r"(?:btc|bitcoin)",
            r"(?:eth|ethereum)",
            r"(?:sol|solana)",
            r"(?:ada|cardano)",
            r"(?:dot|polkadot)",
        ]
        
        for pattern in coin_patterns:
            match = re.search(pattern, text, re.IGNORECASE)
            if match:
                coin = match.group(0).upper()
                # Normalize coin names
                if coin.startswith("HB"):
                    args["symbol"] = "HBARUSDT"
                elif coin == "BTC":
                    args["symbol"] = "BTCUSDT"
                elif coin == "ETH":
                    args["symbol"] = "ETHUSDT"
                elif coin == "SOL":
                    args["symbol"] = "SOLUSDT"
                break
        
        # Extract amount
        amount_match = re.search(r"(\d+(?:\.\d+)?)", text)
        if amount_match:
            try:
                args["amount"] = float(amount_match.group(1))
            except ValueError:
                pass
        
        return args
    
    @staticmethod
    def generate_fallback_response(intent: str, args: Dict[str, Any]) -> str:
        """
        Generate a fallback response based on detected intent.
        
        Args:
            intent: Detected intent
            args: Extracted arguments
            
        Returns:
            Generated response string
        """
        if intent == "greeting":
            return random.choice(FallbackHeuristics.GREETING_RESPONSES)
        
        # Get base response template
        response = FallbackHeuristics.FALLBACK_RESPONSES.get(
            intent,
            FallbackHeuristics.FALLBACK_RESPONSES["default"]
        )
        
        # Handle dict responses (like get_price)
        if isinstance(response, dict):
            symbol = args.get("symbol", "default")
            # Extract base coin from symbol
            base = symbol.replace("USDT", "").lower() if symbol else "default"
            response = response.get(base, response.get("default", ""))
        
        return response
    
    @staticmethod
    def should_use_fallback(message: str, ollama_available: bool) -> bool:
        """
        Determine if fallback should be used.
        
        Args:
            message: User message
            ollama_available: Whether Ollama is available
            
        Returns:
            True if fallback should be used
        """
        # Always use fallback if Ollama is not available
        if not ollama_available:
            return True
        
        # Check for simple greeting
        normalized = re.sub(r"[^a-zA-Z ]+", " ", (message or "").lower()).strip()
        if normalized in {"hi", "hello", "hey", "yo", "salut", "bonjour", "bonsoir"}:
            return True
        
        return False
    
    @staticmethod
    def build_fallback_response(message: str) -> Dict[str, Any]:
        """
        Build complete fallback response.
        
        Args:
            message: User message
            
        Returns:
            Dictionary with response components
        """
        intent, args = FallbackHeuristics.detect_intent(message)
        
        if intent is None:
            # No specific intent detected, return help message
            return {
                "response": "🤔 I'm not sure what you're asking. I can help with:\n"
                           "• 📊 Checking prices\n"
                           "• 🟢 Buying crypto\n"
"• 🔴 Selling crypto\n"
                           "• 📈 Market predictions\n"
                           "• 🛡️ Risk analysis\n"
                           "• 💼 Portfolio check\n\n"
                           "What would you like to do?",
                "intent": "help",
                "tool": "none",
                "confidence": 0.3,
            }
        
        # Generate response
        response = FallbackHeuristics.generate_fallback_response(intent, args)
        
        # Map intent to tool
        tool_map = {
            "get_price": "get_price",
            "buy": "buy",
            "sell": "sell",
            "portfolio": "portfolio",
            "predict": "predict",
            "risk": "risk",
            "explain": "explain",
            "greeting": "none",
        }
        
        return {
            "response": response,
            "intent": intent,
            "tool": tool_map.get(intent, "none"),
            "confidence": 0.6,
            "args": args,
        }


class KeywordDetector:
    """Advanced keyword-based detection for fallback mode."""
    
    # Price keywords
    PRICE_KEYWORDS = ["price", "cost", "value", "worth", "trading at", "how much"]
    
    # Buy keywords
    BUY_KEYWORDS = ["buy", "purchase", "get", "acquire", "long", "invest in"]
    
    # Sell keywords  
    SELL_KEYWORDS = ["sell", "sell off", "liquidate", "short", "dump"]
    
    # Portfolio keywords
    PORTFOLIO_KEYWORDS = ["portfolio", "holdings", "positions", "assets", "coins", "tokens"]
    
    @classmethod
    def extract_symbol_from_message(cls, message: str) -> Optional[str]:
        """Extract trading symbol from message."""
        message_lower = message.lower()
        
        # Common crypto symbols
        symbols = {
            "hb": "HBARUSDT",
            "hbar": "HBARUSDT",
            "btc": "BTCUSDT",
            "bitcoin": "BTCUSDT",
            "eth": "ETHUSDT",
            "ethereum": "ETHUSDT",
            "sol": "SOLUSDT",
            "solana": "SOLUSDT",
            "ada": "ADAUSDT",
            "cardano": "ADAUSDT",
            "dot": "DOTUSDT",
            "polkadot": "DOTUSDT",
        }
        
        for keyword, symbol in symbols.items():
            if keyword in message_lower:
                return symbol
        
        # Default to HBAR
        return "HBARUSDT"
    
    @classmethod
    def extract_amount_from_message(cls, message: str) -> Optional[float]:
        """Extract trading amount from message."""
        # Match numbers
        match = re.search(r"(\d+(?:\.\d+)?)", message)
        if match:
            try:
                return float(match.group(1))
            except ValueError:
                pass
        return None

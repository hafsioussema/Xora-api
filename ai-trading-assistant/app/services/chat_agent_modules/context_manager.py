"""
Context Management Module - Part of Chat Agent Refactoring.

This module handles building and managing context for the LLM.
It manages conversation history, user profiles, RAG context, and memory.

Responsibilities:
- Build context from conversation history
- Manage short-term memory (recent messages)
- Integrate RAG context
- Handle user profile context
- Limit context size to prevent token overflow
"""

import structlog
from typing import List, Dict, Any, Optional
from datetime import datetime

logger = structlog.get_logger(__name__)


class ContextManager:
    """Manages context building for LLM interactions."""
    
    # Configuration
    MAX_CONTEXT_TOKENS = 200  # Max tokens for context
    SHORT_TERM_MEMORY_MESSAGES = 2  # Number of recent messages to include
    MAX_HISTORY_MESSAGES = 10  # Maximum history messages
    
    def __init__(
        self,
        db,
        chat_history,
        user_memory,
        vector_store=None,
        hybrid_rag_service=None,
    ):
        self.db = db
        self.chat_history = chat_history
        self.user_memory = user_memory
        self.vector_store = vector_store
        self.hybrid_rag_service = hybrid_rag_service
    
    async def build_context(
        self,
        user_id: str,
        session_id: str,
        current_message: str,
    ) -> Dict[str, Any]:
        """
        Build complete context for LLM interaction.
        
        Args:
            user_id: User identifier
            session_id: Current session identifier
            current_message: Current user message
            
        Returns:
            Dictionary containing all context components
        """
        # Run independent context fetches in parallel
        results = await self._fetch_context_components_parallel(
            user_id, 
            session_id, 
            current_message
        )
        
        # Build final context
        context = {
            "short_term_memory": results["short_term_memory"],
            "rag_context": results["rag_context"],
            "user_profile": results["user_profile"],
            "system_prompt": self._build_system_prompt(results["user_profile"]),
            "sources": results["sources"],
        }
        
        return context
    
    async def _fetch_context_components_parallel(
        self,
        user_id: str,
        session_id: str,
        current_message: str,
    ) -> Dict[str, Any]:
        """Fetch multiple context components in parallel."""
        # These can run concurrently
        short_term_task = self._get_short_term_memory(session_id)
        rag_task = self._get_rag_context(current_message)
        profile_task = self._get_user_profile(user_id)
        
        # Run in parallel
        import asyncio
        results = await asyncio.gather(
            short_term_task,
            rag_task,
            profile_task,
            return_exceptions=True
        )
        
        # Handle results
        short_term = results[0] if not isinstance(results[0], Exception) else []
        rag_context = results[1] if not isinstance(results[1], Exception) else ""
        user_profile = results[2] if not isinstance(results[2], Exception) else {}
        
        # Determine sources
        sources = []
        if rag_context:
            sources.append("rag_history")
        
        return {
            "short_term_memory": short_term,
            "rag_context": rag_context,
            "user_profile": user_profile,
            "sources": sources,
        }
    
    async def _get_short_term_memory(self, session_id: str) -> List[Dict[str, Any]]:
        """Get recent messages for short-term memory."""
        try:
            cursor = self.chat_history.find(
                {"session_id": session_id}
            ).sort("timestamp", -1).limit(self.SHORT_TERM_MEMORY_MESSAGES)
            
            messages = await cursor.to_list(length=self.SHORT_TERM_MEMORY_MESSAGES)
            
            # Reverse to get chronological order
            return list(reversed(messages))
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.warning(f"Failed to get short term memory: {e}")
            return []
    
    async def _get_rag_context(self, query: str) -> str:
        """Get RAG context for the query."""
        if not self.hybrid_rag_service:
            return ""
            
        try:
            results = await self.hybrid_rag_service.search(query, limit=3)
            if results:
                # Format as context string
                context_parts = []
                for result in results:
                    if isinstance(result, dict):
                        content = result.get("content", result.get("text", ""))
                        if content:
                            context_parts.append(content)
                
                return "\n\n".join(context_parts[:3])
            return ""
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.warning(f"RAG context fetch failed: {e}")
            return ""
    
    async def _get_user_profile(self, user_id: str) -> Dict[str, Any]:
        """Get user profile and preferences."""
        try:
            profile = await self.user_memory.get_profile(user_id)
            return profile or {}
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.warning(f"Failed to get user profile: {e}")
            return {}
    
    def _build_system_prompt(self, user_profile: Dict[str, Any]) -> str:
        """Build system prompt with user context."""
        base_prompt = """You are MarketMind, a friendly crypto trading assistant for HBAR.

RULES:
1) If a tool is needed, output on FIRST line: TOOL:{"tool":"name","args":{...}}
2) Answer in 2-3 short sentences MAX. Use simple words anyone can understand.
3) Use emojis and bullet points. No jargon.
4) For greetings, just reply naturally. No tools.

TOOLS: get_price, buy, sell, portfolio, predict, risk, explain

STYLE:
- Explain like talking to a friend who is new to crypto
- Instead of "RSI is oversold at 28" say " Price dropped a lot and looks cheap right now"
- Instead of "MACD crossover" say " Momentum is turning positive"
- Give a clear emoji verdict:  Good to buy,  Wait,  Risky
- Keep it SHORT and actionable
"""
        # Add user-specific context if available
        if user_profile:
            experience = user_profile.get("experience_level", "beginner")
            if experience == "advanced":
                base_prompt += "\nYou can use more technical terms for this experienced user.\n"
        
        return base_prompt
    
    def format_context_for_llm(
        self,
        context: Dict[str, Any],
        conversation_history: List[Dict[str, Any]],
    ) -> str:
        """
        Format context into a prompt string for the LLM.
        
        Args:
            context: Context dictionary from build_context
            conversation_history: Full conversation history
            
        Returns:
            Formatted prompt string
        """
        parts = []
        
        # System prompt
        parts.append(context.get("system_prompt", ""))
        
        # Short term memory
        short_term = context.get("short_term_memory", [])
        if short_term:
            parts.append("\n### Recent conversation:\n")
            for msg in short_term:
                role = msg.get("role", "user")
                content = msg.get("content", "")
                parts.append(f"{role}: {content}")
        
        # RAG context
        rag = context.get("rag_context", "")
        if rag:
            parts.append(f"\n### Relevant context:\n{rag}")
        
        return "\n\n".join(parts)
    
    async def update_memory_after_response(
        self,
        user_id: str,
        session_id: str,
        user_message: str,
        assistant_response: str,
    ) -> None:
        """
        Update memory after a response is generated.
        
        Args:
            user_id: User identifier
            session_id: Session identifier
            user_message: User's message
            assistant_response: Assistant's response
        """
        try:
            # Store in user memory if significant
            if len(assistant_response) > 100:
                await self.user_memory.add_interaction(
                    user_id,
                    user_message,
                    assistant_response
                )
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.warning(f"Failed to update memory: {e}")


class ContextBuilder:
    """Helper class for building specific context types."""
    
    @staticmethod
    def build_rag_prompt(query: str, context: str) -> str:
        """Build prompt with RAG context."""
        return f"""Based on the following context, answer the user's question.

Context:
{context}

User question: {query}

Answer:"""
    
    @staticmethod
    def build_conversation_prompt(
        history: List[Dict[str, Any]],
        current_message: str,
    ) -> str:
        """Build prompt from conversation history."""
        parts = []
        
        for msg in history[-ContextManager.MAX_HISTORY_MESSAGES:]:
            role = msg.get("role", "user")
            content = msg.get("content", "")
            parts.append(f"{role}: {content}")
        
        parts.append(f"user: {current_message}")
        
        return "\n\n".join(parts)

"""
Ollama Service with Progressive Timeout and Retry Logic.

Provides:
- Progressive timeout strategy (short -> medium -> long)
- Adaptive retry with exponential backoff
- Cache integration for RAG queries

Usage:
    service = OllamaService()
    
    # Call with progressive timeout
    response = await service.call_with_progressive_timeout(
        system_prompt,
        user_message,
        model="llama3.2:latest"
    )
"""

import structlog
import time
from typing import Any, Optional
import httpx

from app.config import settings
from app.services.cache_service import cache_service
from app.services.ollama_handler import OllamaHandler

logger = structlog.get_logger(__name__)


# Timeout configuration (in seconds)
TIMEOUT_STRATEGY = {
    "short": 10,    # First attempt: 10s for quick responses
    "medium": 30,   # Second attempt: 30s for standard queries
    "long": 60,     # Third attempt: 60s for complex analysis
}

# Retry configuration
MAX_RETRIES = 3
BASE_BACKOFF = 1.0  # seconds
MAX_BACKOFF = 10.0  # seconds


class ProgressiveTimeoutOllama:
    """
    Ollama wrapper with progressive timeout strategy.
    
    Strategy:
    1. First attempt: Short timeout (10s) - for simple queries
    2. Second attempt: Medium timeout (30s) - for standard queries
    3. Third attempt: Long timeout (60s) - for complex analysis
    """
    
    def __init__(
        self,
        ollama_url: Optional[str] = None,
        model: Optional[str] = None,
        enable_cache: bool = True
    ):
        self.ollama_url = ollama_url or settings.ollama_base_url
        self.model = model or settings.ollama_model
        self.enable_cache = enable_cache
        self.handler = OllamaHandler(
            ollama_url=self.ollama_url,
            default_model=self.model,
            request_timeout_seconds=TIMEOUT_STRATEGY["short"],
            stream_timeout_seconds=TIMEOUT_STRATEGY["long"],
            max_retries=1  # We handle retries ourselves
        )
    
    async def call_with_progressive_timeout(
        self,
        system_prompt: str,
        user_message: str,
        model: Optional[str] = None,
        use_cache: bool = True
    ) -> dict[str, Any]:
        """
        Call Ollama with progressive timeout strategy.
        
        Args:
            system_prompt: System prompt
            user_message: User message
            model: Optional model override
            use_cache: Whether to use RAG cache
            
        Returns:
            Dict with response, metadata
        """
        target_model = model or self.model
        start_time = time.perf_counter()
        
        # Check cache first
        if use_cache and self.enable_cache:
            cached = await cache_service.get_cached_rag_response(
                prompt=user_message,
                context=system_prompt
            )
            if cached:
                logger.info("ollama_cache_hit", extra={
                    "prompt_length": len(user_message),
                    "cached": True
                })
                return {
                    "response": cached.get("response", ""),
                    "from_cache": True,
                    "cached_response": cached,
                    "timing_ms": int((time.perf_counter() - start_time) * 1000)
                }
        
        # Progressive timeout attempts
        timeout_levels = ["short", "medium", "long"]
        last_error = None
        
        for attempt_idx, timeout_level in enumerate(timeout_levels):
            timeout = TIMEOUT_STRATEGY[timeout_level]
            attempt_num = attempt_idx + 1
            
            logger.info("ollama_progressive_timeout_attempt", extra={
                "attempt": attempt_num,
                "timeout_level": timeout_level,
                "timeout_seconds": timeout,
                "model": target_model
            })
            
            try:
                # Update handler timeout
                self.handler.request_timeout_seconds = timeout
                
                response = await self.handler.call(
                    system=system_prompt,
                    user_msg=user_message,
                    model=target_model
                )
                
                timing_ms = int((time.perf_counter() - start_time) * 1000)
                
                result = {
                    "response": response,
                    "from_cache": False,
                    "timing_ms": timing_ms,
                    "attempts": attempt_num,
                    "timeout_level": timeout_level,
                    "model": target_model
                }
                
                # Cache successful response
                if use_cache and self.enable_cache and response:
                    await cache_service.cache_rag_response(
                        prompt=user_message,
                        response=result,
                        context=system_prompt
                    )
                    logger.info("ollama_response_cached", extra={
                        "prompt_length": len(user_message),
                        "timing_ms": timing_ms
                    })
                
                return result
                
            except (httpx.ReadTimeout, httpx.ConnectTimeout) as e:
                last_error = e
                logger.warning(
                    "ollama_timeout_level_failed",
                    extra={
                        "timeout_level": timeout_level,
                        "timeout_seconds": timeout,
                        "attempt": attempt_num,
                        "error": str(e)
                    }
                )
                
                # Don't retry on last attempt
                if attempt_idx < len(timeout_levels) - 1:
                    backoff = min(
                        BASE_BACKOFF * (2 ** attempt_idx),
                        MAX_BACKOFF
                    )
                    logger.info("ollama_retry_backoff", extra={
                        "backoff_seconds": backoff,
                        "next_timeout": TIMEOUT_STRATEGY[timeout_levels[attempt_idx + 1]]
                    })
                    import asyncio
                    await asyncio.sleep(backoff)
                    
            except (Exception, ValueError, TypeError, KeyError) as e:
                # Non-timeout error, don't retry
                logger.error("ollama_non_retryable_error", extra={
                    "error": str(e),
                    "error_type": type(e).__name__
                })
                last_error = e
                break
        
        # All attempts failed
        timing_ms = int((time.perf_counter() - start_time) * 1000)
        
        return {
            "response": None,
            "error": str(last_error),
            "from_cache": False,
            "timing_ms": timing_ms,
            "attempts": len(timeout_levels),
            "success": False
        }
    
    async def stream_with_progressive_timeout(
        self,
        system_prompt: str,
        user_message: str,
        model: Optional[str] = None
    ):
        """
        Stream from Ollama with progressive timeout.
        
        Note: Streaming uses the longest timeout since we can't
        easily retry mid-stream. For critical queries, consider
        using call_with_progressive_timeout instead.
        """
        target_model = model or self.model
        
        # Use longest timeout for streaming
        self.handler.stream_timeout_seconds = TIMEOUT_STRATEGY["long"]
        
        try:
            async for token in self.handler.stream(
                system=system_prompt,
                user_msg=user_message,
                model=target_model
            ):
                yield token
        except (Exception, ValueError, TypeError, KeyError) as e:
            logger.error("ollama_stream_error", extra={
                "error": str(e),
                "error_type": type(e).__name__
            })
            yield None  # Signal error to caller
    
    async def health_check(self) -> dict[str, Any]:
        """
        Check Ollama availability and responsiveness.
        
        Returns:
            Dict with health status
        """
        start = time.perf_counter()
        try:
            # Quick test with minimal prompt
            response = await self.handler.call(
                system="You are a helpful assistant.",
                user_msg="Hi",
                model=self.model
            )
            timing_ms = int((time.perf_counter() - start) * 1000)
            
            return {
                "healthy": True,
                "response_time_ms": timing_ms,
                "model": self.model,
                "url": self.ollama_url
            }
        except (Exception, ValueError, TypeError, KeyError) as e:
            timing_ms = int((time.perf_counter() - start) * 1000)
            return {
                "healthy": False,
                "error": str(e),
                "response_time_ms": timing_ms,
                "model": self.model,
                "url": self.ollama_url
            }


# Singleton instance
ollama_service = ProgressiveTimeoutOllama()

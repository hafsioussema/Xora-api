"""
Redis Cache Service with TTL and Event-based Invalidation.

Provides:
- Time-based TTL expiration
- Event-driven cache invalidation for market data
- Pub/Sub for real-time cache updates
- RAG query caching

Usage:
    cache = RedisCacheService()
    
    # Store with TTL (in seconds)
    await cache.set("key", "value", ttl=3600)
    
    # Get value
    value = await cache.get("key")
    
    # Invalidate on market event
    await cache.invalidate_market_data("BTC/USDT", "1h")
    
    # Subscribe to market updates
    await cache.subscribe_market_updates(callback)
"""

import hashlib
import json
import logging
import asyncio
from typing import Any, Callable, Optional
import redis.asyncio as redis
from redis.asyncio.client import PubSub

from app.config import settings

logger = logging.getLogger(__name__)


class RedisCacheService:
    """Redis-based cache service with TTL and event-driven invalidation."""

    CACHE_NAMESPACE_VERSION = "v2"
    
    # Default TTL values (in seconds)
    DEFAULT_RAG_TTL = 3600  # 1 hour for RAG queries
    DEFAULT_MARKET_TTL = 300  # 5 minutes for market data
    
    # Market data thresholds for invalidation
    PRICE_CHANGE_THRESHOLD = 0.05  # 5% price change
    VOLUME_SPIKE_THRESHOLD = 2.0  # 2x average volume
    
    # Pub/Sub channels
    MARKET_UPDATES_CHANNEL = "market_updates"

    @classmethod
    def _cache_namespace(cls) -> str:
        return f"cache:{cls.CACHE_NAMESPACE_VERSION}"

    @staticmethod
    def _stable_serialize(value: Any) -> str:
        """Canonical JSON serialization for deterministic hashing."""
        return json.dumps(value, default=str, sort_keys=True, separators=(",", ":"), ensure_ascii=True)
    
    def __init__(self, redis_url: Optional[str] = None):
        self.redis_url = redis_url or settings.redis_url
        self._client: Optional[redis.Redis] = None
        self._pubsub: Optional[PubSub] = None
        self._market_listeners: list[Callable] = []
        
    async def get_client(self) -> redis.Redis:
        """Get or create Redis client."""
        if self._client is None:
            self._client = redis.from_url(
                self.redis_url,
                encoding="utf-8",
                decode_responses=True
            )
        return self._client
    
    async def close(self):
        """Close Redis connections."""
        if self._pubsub:
            await self._pubsub.close()
        if self._client:
            await self._client.close()
    
    # ── Cache Operations ─────────────────────────────────────────
    
    async def set(
        self,
        key: str,
        value: Any,
        ttl: int = DEFAULT_RAG_TTL,
        nx: bool = False
    ) -> bool:
        """
        Store value in cache with TTL.
        
        Args:
            key: Cache key
            value: Value to store (will be JSON serialized)
            ttl: Time to live in seconds
            nx: Only set if not exists
            
        Returns:
            True if set successfully
        """
        client = await self.get_client()
        try:
            serialized = json.dumps(value, default=str)
            result = await client.set(key, serialized, ex=ttl, nx=nx)
            logger.debug("cache_set", extra={"key": key, "ttl": ttl, "success": bool(result)})
            return bool(result)
        except Exception as e:
            logger.error("cache_set_error", extra={"key": key, "error": str(e)})
            return False
    
    async def get(self, key: str) -> Optional[Any]:
        """
        Retrieve value from cache.
        
        Args:
            key: Cache key
            
        Returns:
            Cached value or None if not found/expired
        """
        client = await self.get_client()
        try:
            value = await client.get(key)
            if value is None:
                return None
            return json.loads(value)
        except Exception as e:
            logger.error("cache_get_error", extra={"key": key, "error": str(e)})
            return None
    
    async def delete(self, key: str) -> bool:
        """Delete key from cache."""
        client = await self.get_client()
        result = await client.delete(key)
        return result > 0
    
    async def exists(self, key: str) -> bool:
        """Check if key exists in cache."""
        client = await self.get_client()
        return await client.exists(key) > 0
    
    async def keys(self, pattern: str) -> list[str]:
        """Get keys matching pattern."""
        client = await self.get_client()
        return await client.keys(pattern)
    
    # ── RAG Query Caching ───────────────────────────────────────
    
    def generate_rag_cache_key(
        self,
        prompt: str,
        context: Optional[str] = None,
        intent: Optional[str] = None
    ) -> str:
        """
        Generate cache key for RAG query.
        
        Args:
            prompt: User prompt
            context: Additional context
            intent: User intent
            
        Returns:
            Cache key (hash-based)
        """
        payload = {
            "prompt": prompt,
            "context": context or "",
            "intent": intent or "",
        }
        serialized = self._stable_serialize(payload)
        hash_val = hashlib.sha256(serialized.encode("utf-8")).hexdigest()
        return f"{self._cache_namespace()}:rag:{hash_val}"
    
    async def get_cached_rag_response(
        self,
        prompt: str,
        context: Optional[str] = None,
        intent: Optional[str] = None
    ) -> Optional[dict]:
        """
        Get cached RAG response if available.
        
        Args:
            prompt: User prompt
            context: RAG context
            intent: Classified intent
            
        Returns:
            Cached response dict or None
        """
        key = self.generate_rag_cache_key(prompt, context, intent)
        return await self.get(key)
    
    async def cache_rag_response(
        self,
        prompt: str,
        response: dict,
        context: Optional[str] = None,
        intent: Optional[str] = None,
        ttl: int = DEFAULT_RAG_TTL
    ) -> bool:
        """
        Cache RAG response.
        
        Args:
            prompt: User prompt
            response: LLM response to cache
            context: RAG context used
            intent: Classified intent
            ttl: Time to live in seconds
            
        Returns:
            True if cached successfully
        """
        key = self.generate_rag_cache_key(prompt, context, intent)
        return await self.set(key, response, ttl=ttl)
    
    # ── Market Data Caching ─────────────────────────────────────
    
    def generate_market_cache_key(self, symbol: str, timeframe: str) -> str:
        """Generate cache key for market data."""
        return f"{self._cache_namespace()}:market:{symbol.upper()}:{timeframe}"
    
    async def get_cached_market_data(
        self,
        symbol: str,
        timeframe: str
    ) -> Optional[dict]:
        """Get cached market data."""
        key = self.generate_market_cache_key(symbol, timeframe)
        return await self.get(key)
    
    async def cache_market_data(
        self,
        symbol: str,
        timeframe: str,
        data: dict,
        ttl: int = DEFAULT_MARKET_TTL
    ) -> bool:
        """Cache market data with TTL."""
        key = self.generate_market_cache_key(symbol, timeframe)
        return await self.set(key, data, ttl=ttl)
    
    async def invalidate_market_data(
        self,
        symbol: str,
        timeframe: Optional[str] = None
    ) -> int:
        """
        Invalidate market data cache for symbol/timeframe.
        
        Called when significant market events occur.
        
        Args:
            symbol: Trading symbol (e.g., "BTC/USDT")
            timeframe: Optional timeframe, if None invalidates all
            
        Returns:
            Number of keys invalidated
        """
        client = await self.get_client()
        
        if timeframe:
            key = self.generate_market_cache_key(symbol, timeframe)
            result = await client.delete(key)
            logger.info("market_cache_invalidated", extra={"key": key, "count": result})
            return result
        else:
            # Invalidate all timeframes for symbol
            pattern = f"{self._cache_namespace()}:market:{symbol.upper()}:*"
            keys = await client.keys(pattern)
            if keys:
                result = await client.delete(*keys)
                logger.info("market_cache_invalidated", extra={"pattern": pattern, "count": result})
                return result
            return 0
    
    # ── Event-driven Invalidation ───────────────────────────────
    
    async def publish_market_update(
        self,
        symbol: str,
        event_type: str,
        data: dict
    ) -> int:
        """
        Publish market update event for cache invalidation.
        
        Args:
            symbol: Trading symbol
            event_type: Type of event (price_change, volume_spike, etc.)
            data: Event data
            
        Returns:
            Number of subscribers notified
        """
        client = await self.get_client()
        message = {
            "symbol": symbol,
            "event_type": event_type,
            "data": data
        }
        result = await client.publish(
            self.MARKET_UPDATES_CHANNEL,
            json.dumps(message, default=str)
        )
        logger.debug("market_update_published", extra={
            "symbol": symbol,
            "event_type": event_type,
            "subscribers": result
        })
        return result
    
    async def subscribe_market_updates(
        self,
        callback: Callable[[dict], Any]
    ) -> None:
        """
        Subscribe to market update events.
        
        Args:
            callback: Function to call when market update received
        """
        self._market_listeners.append(callback)
        
        if self._pubsub is None:
            client = await self.get_client()
            self._pubsub = client.pubsub()
            await self._pubsub.subscribe(self.MARKET_UPDATES_CHANNEL)
            
            # Start listening in background
            asyncio.create_task(self._listen_to_market_updates())
    
    async def _listen_to_market_updates(self):
        """Background task to listen to market updates."""
        try:
            async for message in self._pubsub.listen():
                if message["type"] == "message":
                    try:
                        data = json.loads(message["data"])
                        for listener in self._market_listeners:
                            try:
                                await listener(data)
                            except Exception as e:
                                logger.error("market_listener_error", extra={
                                    "error": str(e)
                                })
                    except json.JSONDecodeError:
                        pass
        except Exception as e:
            logger.error("market_subscription_error", extra={"error": str(e)})
    
    async def check_and_invalidate_on_market_event(
        self,
        symbol: str,
        old_price: float,
        new_price: float,
        volume: float,
        avg_volume: float
    ) -> bool:
        """
        Check if market event should trigger cache invalidation.
        
        Args:
            symbol: Trading symbol
            old_price: Previous price
            new_price: Current price
            volume: Current volume
            avg_volume: Average volume
            
        Returns:
            True if invalidation occurred
        """
        invalidated = False
        
        # Check price change
        if old_price > 0:
            price_change = abs(new_price - old_price) / old_price
            if price_change > self.PRICE_CHANGE_THRESHOLD:
                await self.publish_market_update(
                    symbol,
                    "price_change",
                    {
                        "old_price": old_price,
                        "new_price": new_price,
                        "change_pct": price_change * 100
                    }
                )
                invalidated = True
        
        # Check volume spike
        if avg_volume > 0 and volume > avg_volume * self.VOLUME_SPIKE_THRESHOLD:
            await self.publish_market_update(
                symbol,
                "volume_spike",
                {
                    "volume": volume,
                    "avg_volume": avg_volume,
                    "ratio": volume / avg_volume
                }
            )
            invalidated = True
        
        return invalidated


# Singleton instance
cache_service = RedisCacheService()


# Import asyncio for background task
import asyncio

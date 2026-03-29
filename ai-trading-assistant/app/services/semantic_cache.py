import json
import logging
from typing import Optional, Dict, Any, List
import numpy as np

try:
    from redis import Redis
except ImportError:
    Redis = None

from app.config import settings
from app.services.embedding import EmbeddingService

logger = logging.getLogger(__name__)

class SemanticCache:
    """
    A lightweight, Redis-backed semantic cache for LLM queries.
    It embeds the incoming query and performs a similarity check against cached queries.
    If similarity > threshold, returns the cached response.
    """
    def __init__(self, embedding_service: EmbeddingService, threshold: float = 0.90):
        self.embedding_service = embedding_service
        self.threshold = threshold
        self.enabled = False
        self.redis_client = None
        self.prefix = "semantic_cache:"
        
        try:
            # Assuming REDIS_URL or fallback to localhost
            redis_url = getattr(settings, "redis_url", "redis://localhost:6379/0")
            if Redis is not None:
                self.redis_client = Redis.from_url(redis_url, decode_responses=False)
                # Ping to check connection
                self.redis_client.ping()
                self.enabled = True
                logger.info("SemanticCache initialized via Redis")
        except Exception as e:
            logger.warning(f"SemanticCache disabled, could not connect to Redis: {e}")

    async def check(self, query: str, intent: str) -> Optional[Dict[str, Any]]:
        if not self.enabled or not self.redis_client:
            return None
        
        try:
            # Only cache MARKET_ANALYSIS or predictable intents for now
            if intent not in ("market_analysis", "education"):
                return None

            query_emb = await self.embedding_service.embed_text(query)
            query_vector = np.array(query_emb)

            # Retrieve all cached keys
            keys = self.redis_client.keys(f"{self.prefix}*")
            if not keys:
                return None

            best_match: Optional[Dict[str, Any]] = None
            highest_sim = 0.0

            # O(N) lookup. For small cache, this is perfectly viable locally.
            # In a massive prod env, we'd use RediSearch (Redis Stack) FT.SEARCH.
            for key in keys:
                try:
                    data_bytes = self.redis_client.get(key)
                    if not data_bytes:
                        continue
                    data = json.loads(data_bytes)
                    cached_emb = np.array(data.get("embedding", []))
                    if cached_emb.size == 0:
                        continue

                    # Cosine similarity
                    sim = np.dot(query_vector, cached_emb) / (np.linalg.norm(query_vector) * np.linalg.norm(cached_emb))
                    if sim > highest_sim and sim >= self.threshold:
                        highest_sim = sim
                        best_match = data.get("response")
                except Exception as ex:
                    logger.debug(f"Error parsing cache key {key}: {ex}")

            if best_match:
                logger.info(f"Semantic Cache Hit! Similarity: {highest_sim:.3f}")
                best_match["cache_hit"] = True
                best_match["similarity"] = highest_sim
                return best_match

        except Exception as e:
            logger.error(f"Semantic cache check failed: {e}")
        return None

    async def store(self, query: str, intent: str, response: Dict[str, Any], ttl_seconds: int = 3600) -> None:
        if not self.enabled or not self.redis_client:
            return
            
        if intent not in ("market_analysis", "education"):
            return

        try:
            # We don't want to cache empty responses or massive errors
            if not response.get("response") or "error" in response:
                return

            query_emb = await self.embedding_service.embed_text(query)
            
            import hashlib
            query_hash = hashlib.md5(query.encode("utf-8")).hexdigest()
            key = f"{self.prefix}{query_hash}"

            cache_data = {
                "query": query,
                "embedding": query_emb,
                "response": response,
                "intent": intent
            }
            
            self.redis_client.setex(key, ttl_seconds, json.dumps(cache_data))
            logger.debug(f"Stored query in semantic cache: {query[:50]}...")
            
        except Exception as e:
            logger.error(f"Failed to store in semantic cache: {e}")

"""
Optional Redis connection helper.
If Redis is unavailable the app still works — caching is skipped gracefully.
"""
import structlog
from redis.asyncio import Redis, from_url
from app.config import settings

logger = structlog.get_logger(__name__)

_redis: Redis | None = None


async def connect_to_redis() -> None:
    """Attempt to connect to Redis. Failures are logged, not raised."""
    global _redis
    try:
        _redis = from_url(settings.redis_url, decode_responses=True)
        await _redis.ping()
        logger.info(" Redis connected at %s", settings.redis_url)
    except (Exception, ValueError, TypeError, KeyError) as exc:
        logger.warning("  Redis unavailable (%s) — caching disabled.", exc)
        _redis = None


async def close_redis_connection() -> None:
    """Close the Redis client if it exists."""
    global _redis
    if _redis is not None:
        await _redis.close()
        _redis = None


def get_redis() -> Redis | None:
    """Return the Redis client or None."""
    return _redis

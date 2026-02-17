"""
FastAPI dependency injection helpers.
Provides database and optional Redis connections to routes/services.
"""
from motor.motor_asyncio import AsyncIOMotorDatabase
from redis.asyncio import Redis
from fastapi import Request


async def get_database(request: Request) -> AsyncIOMotorDatabase:
    """Yield the MongoDB database instance from app state."""
    return request.app.state.db


async def get_redis(request: Request) -> Redis | None:
    """Yield the Redis client from app state (may be None)."""
    return getattr(request.app.state, "redis", None)

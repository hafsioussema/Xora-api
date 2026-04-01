"""
FastAPI dependency injection helpers.
Provides database and optional Redis connections to routes/services.
"""
import hashlib
import json

import httpx
from motor.motor_asyncio import AsyncIOMotorDatabase
from redis.asyncio import Redis
from fastapi import Depends, HTTPException, Request, Security
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.requests import HTTPConnection
from slowapi import Limiter
from slowapi.util import get_remote_address

from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator


from app.config import settings

# Global rate limiter
limiter = Limiter(key_func=get_remote_address)
bearer_scheme = HTTPBearer(auto_error=False)


async def get_database(conn: HTTPConnection) -> AsyncIOMotorDatabase:
    """Yield the MongoDB database instance from app state for HTTP and WebSocket contexts."""
    return conn.app.state.db


async def get_redis(conn: HTTPConnection) -> Redis | None:
    """Yield the Redis client from app state (may be None) for HTTP and WebSocket contexts."""
    return getattr(conn.app.state, "redis", None)


def _extract_user_id(payload: dict) -> str | None:
    if not isinstance(payload, dict):
        return None
    direct = (
        payload.get("user_id")
        or payload.get("id")
        or payload.get("_id")
        or payload.get("userId")
        or payload.get("sub")
    )
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    if isinstance(direct, (int, float)):
        return str(direct)

    for container_key in ("user", "data", "result", "profile"):
        nested_container = payload.get(container_key)
        if isinstance(nested_container, dict):
            nested_direct = (
                nested_container.get("user_id")
                or nested_container.get("id")
                or nested_container.get("_id")
                or nested_container.get("userId")
                or nested_container.get("sub")
            )
            if isinstance(nested_direct, str) and nested_direct.strip():
                return nested_direct.strip()
            if isinstance(nested_direct, (int, float)):
                return str(nested_direct)

            nested_user = nested_container.get("user")
            if isinstance(nested_user, dict):
                nested = (
                    nested_user.get("user_id")
                    or nested_user.get("id")
                    or nested_user.get("_id")
                    or nested_user.get("userId")
                    or nested_user.get("sub")
                )
                if isinstance(nested, str) and nested.strip():
                    return nested.strip()
                if isinstance(nested, (int, float)):
                    return str(nested)

    nested_user = payload.get("user")
    if isinstance(nested_user, dict):
        nested = (
            nested_user.get("user_id")
            or nested_user.get("id")
            or nested_user.get("_id")
            or nested_user.get("userId")
            or nested_user.get("sub")
        )
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
        if isinstance(nested, (int, float)):
            return str(nested)
    return None


async def _validate_token_http(token: str) -> str:
    if not token or len(token.strip()) < 16:
        raise HTTPException(status_code=401, detail="Invalid authentication token")

    headers = {
        "x-auth-token": token,
        "authorization": f"Bearer {token}",
    }
    # P0.6: Propagate distributed trace context to NestJS auth gateway
    TraceContextTextMapPropagator().inject(headers)

    validate_candidates = [
        ("GET", settings.auth_validate_url, None),
        ("POST", settings.auth_validate_url, {"token": token}),
    ]

    async with httpx.AsyncClient(timeout=5.0) as client:
        last_status: int | None = None
        for method, url, body in validate_candidates:
            try:
                response = await client.request(method, url, json=body, headers=headers)
            except Exception:
                continue

            last_status = response.status_code
            if response.status_code != 200:
                # Try next candidate if route doesn't exist or method mismatch.
                if response.status_code in (404, 405):
                    continue
                # For auth errors, stop and fail fast.
                if response.status_code in (401, 403):
                    raise HTTPException(status_code=401, detail="Invalid or expired token")
                continue

            try:
                payload = response.json()
            except Exception as exc:
                raise HTTPException(status_code=401, detail="Invalid auth payload") from exc

            user_id = _extract_user_id(payload)
            if user_id:
                return user_id
            continue

    if last_status in (401, 403):
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    raise HTTPException(status_code=401, detail="Auth validation endpoint unavailable or misconfigured")


async def get_authenticated_user_id(
    conn: HTTPConnection,
    bearer: HTTPAuthorizationCredentials | None = Security(bearer_scheme),
    redis: Redis | None = Depends(get_redis),
) -> str:
    """
    Source of truth for authenticated identity.
    Validates x-auth-token / bearer token and returns the real user_id.
    
    x-user-id fallback is only allowed in local/development environments.
    Production enforcement: auth_enabled must be true.
    """
    if not settings.auth_enabled:
        # x-user-id fallback only allowed in local/development mode
        if settings.environment in ("local", "development") and settings.api_debug:
            fallback_user = conn.headers.get("x-user-id", "").strip()
            if fallback_user:
                return fallback_user
        raise HTTPException(status_code=401, detail="Authentication required")

    token = getattr(conn.state, "auth_token", None)
    if not token and bearer is not None:
        token = (bearer.credentials or "").strip()
    if not token:
        auth_header = conn.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
    if not token:
        token = conn.headers.get("x-auth-token", "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Missing authentication token")

    token = token.strip()
    if len(token) < 16 or any(ch.isspace() for ch in token):
        raise HTTPException(status_code=401, detail="Invalid authentication token")

    cache_key = f"session:{hashlib.sha256(token.encode('utf-8')).hexdigest()}"

    if redis is not None:
        try:
            cached = await redis.get(cache_key)
            if cached:
                payload = json.loads(cached)
                cached_user = _extract_user_id(payload)
                if cached_user:
                    return cached_user
        except Exception:
            pass

    user_id = await _validate_token_http(token)

    if redis is not None:
        try:
            await redis.setex(
                cache_key,
                settings.auth_cache_ttl_seconds,
                json.dumps({"user_id": user_id}),
            )
        except Exception:
            pass

    return user_id


def enforce_user_scope(provided_user_id: str | None, authenticated_user_id: str) -> None:
    """Reject attempts to operate on another user's resources."""
    if provided_user_id and provided_user_id != authenticated_user_id:
        raise HTTPException(status_code=403, detail="Forbidden: user scope mismatch")

"""
FastAPI dependency injection helpers.
Provides database and optional Redis connections to routes/services.
"""
import hashlib
import json
import base64

import httpx
from motor.motor_asyncio import AsyncIOMotorDatabase
from redis.asyncio import Redis
from fastapi import Depends, HTTPException, Request
from slowapi import Limiter
from slowapi.util import get_remote_address

from app.config import settings

# Global rate limiter
limiter = Limiter(key_func=get_remote_address)


async def get_database(request: Request) -> AsyncIOMotorDatabase:
    """Yield the MongoDB database instance from app state."""
    return request.app.state.db


async def get_redis(request: Request) -> Redis | None:
    """Yield the Redis client from app state (may be None)."""
    return getattr(request.app.state, "redis", None)


def _extract_user_id(payload: dict) -> str | None:
    if not isinstance(payload, dict):
        return None
    direct = payload.get("user_id") or payload.get("id") or payload.get("userId") or payload.get("sub")
    if isinstance(direct, str) and direct.strip():
        return direct.strip()
    nested_user = payload.get("user")
    if isinstance(nested_user, dict):
        nested = nested_user.get("user_id") or nested_user.get("id") or nested_user.get("userId") or nested_user.get("sub")
        if isinstance(nested, str) and nested.strip():
            return nested.strip()
    return None


def _extract_user_id_from_jwt(token: str) -> str | None:
    """Best-effort JWT payload parsing (no signature verification)."""
    try:
        parts = token.split(".")
        if len(parts) < 2:
            return None
        payload_b64 = parts[1]
        # Pad base64url string if needed.
        payload_b64 += "=" * (-len(payload_b64) % 4)
        decoded = base64.urlsafe_b64decode(payload_b64.encode("utf-8")).decode("utf-8")
        payload = json.loads(decoded)
        if not isinstance(payload, dict):
            return None
        for key in ("sub", "user_id", "userId", "id"):
            value = payload.get(key)
            if isinstance(value, str) and value.strip():
                return value.strip()
    except Exception:
        return None
    return None


async def _validate_token_http(token: str) -> str:
    headers = {
        "x-auth-token": token,
        "authorization": f"Bearer {token}",
    }
    validate_candidates = [
        ("GET", settings.auth_validate_url, None),
        ("POST", settings.auth_validate_url, {"token": token}),
    ]

    # Common NestJS protected profile endpoints.
    if "/api/users/me" not in settings.auth_validate_url:
        validate_candidates.append(("GET", "http://localhost:3001/api/users/me", None))
    if "/api/auth/me" not in settings.auth_validate_url:
        validate_candidates.append(("GET", "http://localhost:3001/api/auth/me", None))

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

            # Valid response but no user id in body: fallback to token claims.
            claim_user_id = _extract_user_id_from_jwt(token)
            if claim_user_id:
                return claim_user_id
            continue

    if last_status in (401, 403):
        raise HTTPException(status_code=401, detail="Invalid or expired token")
    raise HTTPException(status_code=401, detail="Auth validation endpoint unavailable or misconfigured")


async def get_authenticated_user_id(
    request: Request,
    redis: Redis | None = Depends(get_redis),
) -> str:
    """
    Source of truth for authenticated identity.
    Validates x-auth-token / bearer token and returns the real user_id.
    """
    if not settings.auth_enabled:
        fallback_user = request.headers.get("x-user-id", "").strip()
        if fallback_user:
            return fallback_user
        raise HTTPException(status_code=401, detail="Authentication required (auth disabled without x-user-id)")

    token = getattr(request.state, "auth_token", None)
    if not token:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
    if not token:
        token = request.headers.get("x-auth-token", "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Missing authentication token")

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

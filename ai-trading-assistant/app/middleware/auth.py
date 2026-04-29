"""
Authentication middleware utilities.
Extracts auth token from headers and stores it in request state for dependencies.
"""
from __future__ import annotations

import json
import hashlib
import time
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.config import settings
from app.dependencies import _validate_token_http, _extract_user_id

# In-memory fallback cache when Redis is unavailable.
# Key: sha256(token), Value: (user_id, expiry_timestamp)
_mem_token_cache: dict[str, tuple[str, float]] = {}
_MEM_CACHE_TTL = 300  # 5 minutes

class AuthTokenMiddleware(BaseHTTPMiddleware):
    """Attach auth token to request.state and validate identity globally."""

    # Paths that never require authentication
    _PUBLIC_PATHS = frozenset([
        "/", "/docs", "/openapi.json", "/redoc", "/health", "/readyz",
    ])

    # Path prefixes that are public (no auth required)
    _PUBLIC_PREFIXES = (
        "/api/v1/social/leaderboard",
        "/api/v1/social/signals/feed",
        "/api/v1/social/traders/",
    )

    def _is_public(self, path: str) -> bool:
        if path in self._PUBLIC_PATHS:
            return True
        for prefix in self._PUBLIC_PREFIXES:
            if path.startswith(prefix):
                return True
        return False

    def _cors_headers(self, request: Request) -> dict[str, str]:
        """Build minimal CORS headers so the browser shows the real error."""
        origin = request.headers.get("origin", "")
        if origin:
            return {
                "access-control-allow-origin": origin,
                "access-control-allow-credentials": "true",
            }
        return {}

    async def dispatch(self, request: Request, call_next):
        # Whitelisted paths where auth is not strictly required
        if request.method == "OPTIONS" or self._is_public(request.url.path):
            return await call_next(request)

        auth_header = request.headers.get("authorization", "")
        x_auth_token = request.headers.get("x-auth-token", "")
        x_user_id = request.headers.get("x-user-id", "")

        token = x_auth_token.strip()
        if not token and auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()

        request.state.auth_token = token or None
        request.state.auth_claimed_user_id = x_user_id.strip() or None

        if settings.auth_enabled:
            if not token:
                if settings.api_debug and request.state.auth_claimed_user_id:
                    return await call_next(request)
                return JSONResponse(
                    status_code=401,
                    content={"detail": "Missing authentication token"},
                    headers=self._cors_headers(request),
                )

            # Validate using Redis cache → in-memory cache → HTTP Auth service
            redis = getattr(request.app.state, "redis", None)
            token_hash = hashlib.sha256(token.encode('utf-8')).hexdigest()
            cache_key = f"session:{token_hash}"
            
            user_id = None

            # 1. Try Redis cache
            if redis is not None:
                try:
                    cached = await redis.get(cache_key)
                    if cached:
                        user_id = _extract_user_id(json.loads(cached))
                except Exception as _exc:
                    pass  # nosec - intentionally swallowed

            # 2. Try in-memory fallback cache
            if not user_id and token_hash in _mem_token_cache:
                cached_uid, expiry = _mem_token_cache[token_hash]
                if time.time() < expiry:
                    user_id = cached_uid
                else:
                    del _mem_token_cache[token_hash]
            
            # 3. Validate via HTTP to NestJS
            if not user_id:
                try:
                    user_id = await _validate_token_http(token)
                    if user_id:
                        # Store in Redis if available
                        if redis is not None:
                            try:
                                await redis.setex(
                                    cache_key,
                                    settings.auth_cache_ttl_seconds,
                                    json.dumps({"user_id": user_id}),
                                )
                            except Exception as _exc:
                                pass  # nosec - intentionally swallowed
                        # Always store in memory as fallback
                        _mem_token_cache[token_hash] = (user_id, time.time() + _MEM_CACHE_TTL)
                except Exception as exc:
                    detail = exc.detail if hasattr(exc, "detail") else "Invalid authentication token"
                    return JSONResponse(
                        status_code=401,
                        content={"detail": detail},
                        headers=self._cors_headers(request),
                    )
            
            # Auth is valid; override claimed user ID with the verified identity
            request.state.auth_claimed_user_id = user_id

        return await call_next(request)


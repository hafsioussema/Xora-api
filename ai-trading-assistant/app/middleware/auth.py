"""
Authentication middleware utilities.
Extracts auth token from headers and stores it in request state for dependencies.
"""
from __future__ import annotations

import json
import hashlib
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.config import settings
from app.dependencies import _validate_token_http, _extract_user_id

class AuthTokenMiddleware(BaseHTTPMiddleware):
    """Attach auth token to request.state and validate identity globally."""

    async def dispatch(self, request: Request, call_next):
        # Whitelisted paths where auth is not strictly required
        if request.url.path in ["/", "/docs", "/openapi.json", "/redoc", "/health", "/readyz"]:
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
                return JSONResponse(status_code=401, content={"detail": "Missing authentication token"})

            # Validate using Redis cache or HTTP Auth service
            redis = getattr(request.app.state, "redis", None)
            cache_key = f"session:{hashlib.sha256(token.encode('utf-8')).hexdigest()}"
            
            user_id = None
            if redis is not None:
                try:
                    cached = await redis.get(cache_key)
                    if cached:
                        user_id = _extract_user_id(json.loads(cached))
                except Exception as _exc:
                    pass  # nosec - intentionally swallowed
            
            if not user_id:
                try:
                    user_id = await _validate_token_http(token)
                    if redis is not None and user_id:
                        try:
                            await redis.setex(
                                cache_key,
                                settings.auth_cache_ttl_seconds,
                                json.dumps({"user_id": user_id}),
                            )
                        except Exception as _exc:
                            pass  # nosec - intentionally swallowed
                except Exception as exc:
                    detail = exc.detail if hasattr(exc, "detail") else "Invalid authentication token"
                    return JSONResponse(status_code=401, content={"detail": detail})
            
            # Auth is valid; override claimed user ID with the verified identity
            request.state.auth_claimed_user_id = user_id

        return await call_next(request)


"""
Authentication middleware utilities.
Extracts auth token from headers and stores it in request state for dependencies.
"""
from __future__ import annotations

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request


class AuthTokenMiddleware(BaseHTTPMiddleware):
    """Attach auth token to request.state for downstream dependencies."""

    async def dispatch(self, request: Request, call_next):
        auth_header = request.headers.get("authorization", "")
        x_auth_token = request.headers.get("x-auth-token", "")
        x_user_id = request.headers.get("x-user-id", "")

        token = x_auth_token.strip()
        if not token and auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()

        request.state.auth_token = token or None
        request.state.auth_claimed_user_id = x_user_id.strip() or None
        return await call_next(request)


from __future__ import annotations

import time
from datetime import datetime, timezone
from uuid import uuid4

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.core.tracing import set_correlation_id


class CorrelationIdMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        correlation_id = request.headers.get("x-correlation-id") or str(uuid4())
        request.state.correlation_id = correlation_id
        set_correlation_id(correlation_id)
        started = time.perf_counter()
        response = await call_next(request)
        duration_ms = int((time.perf_counter() - started) * 1000)
        db = getattr(request.app.state, "db", None)
        if db is not None:
            try:
                await db.request_traces.insert_one(
                    {
                        "timestamp": datetime.now(timezone.utc),
                        "correlation_id": correlation_id,
                        "route": request.url.path,
                        "method": request.method,
                        "status_code": response.status_code,
                        "duration_ms": duration_ms,
                        "user_id": getattr(request.state, "auth_claimed_user_id", None),
                        "timeout": duration_ms > 30000,
                    }
                )
            except Exception:
                pass
        response.headers["x-correlation-id"] = correlation_id
        response.headers["x-response-time-ms"] = str(duration_ms)
        return response

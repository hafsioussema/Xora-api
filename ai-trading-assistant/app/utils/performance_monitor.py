"""Lightweight response-time diagnostics for async service phases."""
from __future__ import annotations

import inspect
import logging
import time
from functools import wraps
from typing import Any, Callable, TypeVar

logger = logging.getLogger(__name__)

F = TypeVar("F", bound=Callable[..., Any])


class PerformanceMonitor:
    """Track latency for specific phases without changing business logic."""

    @staticmethod
    def start_timer() -> float:
        """Start a high-resolution monotonic timer."""
        return time.perf_counter()

    @staticmethod
    def _result_length(result: Any) -> int:
        if result is None:
            return 0
        if isinstance(result, (str, bytes, bytearray, list, tuple, set, dict)):
            return len(result)
        return len(str(result))

    @staticmethod
    def log_phase(
        phase_name: str,
        start_time: float,
        result: Any = None,
        **extra: Any,
    ) -> int:
        """Log phase duration in milliseconds and optional metadata."""
        duration_ms = int((time.perf_counter() - start_time) * 1000)
        result_length = PerformanceMonitor._result_length(result)
        payload: dict[str, Any] = {
            "phase": phase_name,
            "duration_ms": duration_ms,
            "result_length": result_length,
        }
        payload.update({k: v for k, v in extra.items() if v is not None})
        rendered = " ".join(f"{k}={v}" for k, v in payload.items())
        logger.info("[performance] %s", rendered, extra=payload)
        return duration_ms

    @staticmethod
    def measure_phase(phase_name: str) -> Callable[[F], F]:
        """Decorator to measure async/sync function execution time."""

        def decorator(func: F) -> F:
            if inspect.iscoroutinefunction(func):

                @wraps(func)
                async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                    start = PerformanceMonitor.start_timer()
                    result: Any = None
                    error: str | None = None
                    try:
                        result = await func(*args, **kwargs)
                        return result
                    except Exception as exc:
                        error = type(exc).__name__
                        raise
                    finally:
                        PerformanceMonitor.log_phase(
                            phase_name=phase_name,
                            start_time=start,
                            result=result,
                            error=error,
                        )

                return async_wrapper  # type: ignore[return-value]

            @wraps(func)
            def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
                start = PerformanceMonitor.start_timer()
                result: Any = None
                error: str | None = None
                try:
                    result = func(*args, **kwargs)
                    return result
                except Exception as exc:
                    error = type(exc).__name__
                    raise
                finally:
                    PerformanceMonitor.log_phase(
                        phase_name=phase_name,
                        start_time=start,
                        result=result,
                        error=error,
                    )

            return sync_wrapper  # type: ignore[return-value]

        return decorator

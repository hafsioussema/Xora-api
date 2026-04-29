"""Lightweight tracing helpers.

OpenTelemetry setup is best-effort so local development keeps working even
when exporters are unavailable.
"""
from __future__ import annotations
from contextvars import ContextVar


_TRACER_NAME = "ai-trading-assistant"
_CORRELATION_ID: ContextVar[str] = ContextVar("correlation_id", default="")


class _NoOpSpan:
    def set_attribute(self, *_args, **_kwargs) -> None:
        return None


class _NoOpTracer:
    def start_as_current_span(self, *_args, **_kwargs):
        from contextlib import nullcontext

        return nullcontext(_NoOpSpan())


def initialize_tracing() -> None:
    # Explicit no-op to avoid noisy runtime context/plugin issues in local environments.
    return


def get_tracer():
    return _NoOpTracer()


def get_current_span():
    return _NoOpSpan()


def set_trace_symbol(symbol: str) -> None:
    span = get_current_span()
    if span is not None:
        span.set_attribute("symbol", symbol)


def set_trace_timeframe(timeframe: str) -> None:
    span = get_current_span()
    if span is not None:
        span.set_attribute("timeframe", timeframe)


def set_correlation_id(correlation_id: str) -> None:
    _CORRELATION_ID.set(correlation_id or "")


def get_correlation_id() -> str:
    return _CORRELATION_ID.get() or ""

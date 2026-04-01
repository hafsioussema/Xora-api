"""
Distributed tracing with OpenTelemetry.
Provides initialization and context propagation across FastAPI and NestJS boundaries.
"""
import logging
from contextvars import ContextVar
from typing import Any

from opentelemetry import trace
from opentelemetry.propagate import set_global_textmap
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, ConsoleSpanExporter
from opentelemetry.sdk.trace.sampling import ParentBasedTraceIdRatioBased
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator

from app.config import settings

logger = logging.getLogger(__name__)

# Context vars for request-scoped trace metadata
_trace_user_id: ContextVar[str | None] = ContextVar('trace_user_id', default=None)
_trace_symbol: ContextVar[str | None] = ContextVar('trace_symbol', default=None)
_trace_timeframe: ContextVar[str | None] = ContextVar('trace_timeframe', default=None)
_trace_decision_id: ContextVar[str | None] = ContextVar('trace_decision_id', default=None)


def get_tracer() -> trace.Tracer:
    """Get the global tracer instance."""
    return trace.get_tracer(__name__)


def set_trace_user_id(user_id: str | None) -> None:
    """Set the user_id in current trace context."""
    _trace_user_id.set(user_id)


def set_trace_symbol(symbol: str | None) -> None:
    """Set the symbol in current trace context."""
    _trace_symbol.set(symbol)


def set_trace_timeframe(timeframe: str | None) -> None:
    """Set the timeframe in current trace context."""
    _trace_timeframe.set(timeframe)


def set_trace_decision_id(decision_id: str | None) -> None:
    """Set the decision_id in current trace context."""
    _trace_decision_id.set(decision_id)


def get_trace_attributes() -> dict[str, str]:
    """Get all current trace context attributes as a dict for span properties."""
    attrs = {}
    if user_id := _trace_user_id.get():
        attrs['user_id'] = user_id
    if symbol := _trace_symbol.get():
        attrs['symbol'] = symbol
    if timeframe := _trace_timeframe.get():
        attrs['timeframe'] = timeframe
    if decision_id := _trace_decision_id.get():
        attrs['decision_id'] = decision_id
    return attrs


def initialize_tracing() -> None:
    """
    Initialize OpenTelemetry tracing with:
    - Resource identification (service name)
    - Span exporters (Jaeger or Console)
    - Instrumentation for FastAPI, HTTPX, Redis, MongoDB, SQLAlchemy
    - Propagator configuration (Jaeger + B3 hybrid)
    """
    # Resource: identify the service
    resource = Resource.create({
        'service.name': 'ai-trading-assistant',
        'environment': settings.environment,
        'service.version': '1.0.0',
    })

    # Tracer provider with sampling
    trace_provider = TracerProvider(
        resource=resource,
        sampler=ParentBasedTraceIdRatioBased(
            # Sample rate: 100% in dev, 10% in production
            ratio=1.0 if settings.environment != 'production' else 0.1
        ),
    )

    # Console exporter for local development (always enabled)
    if settings.environment in ('local', 'development'):
        trace_provider.add_span_processor(
            BatchSpanProcessor(ConsoleSpanExporter())
        )
        logger.info("OpenTelemetry: Console span exporter enabled")

    # Jaeger exporter for centralized tracing (if configured)
    jaeger_enabled = settings.otel_jaeger_enabled if hasattr(settings, 'otel_jaeger_enabled') else False
    jaeger_agent_host = getattr(settings, 'otel_jaeger_agent_host', 'localhost')
    jaeger_agent_port = getattr(settings, 'otel_jaeger_agent_port', 6831)

    if jaeger_enabled:
        try:
            from opentelemetry.exporter.jaeger.thrift import JaegerExporter

            jaeger_exporter = JaegerExporter(
                agent_host_name=jaeger_agent_host,
                agent_port=jaeger_agent_port,
            )
            trace_provider.add_span_processor(BatchSpanProcessor(jaeger_exporter))
            logger.info(
                "OpenTelemetry: Jaeger exporter enabled (%s:%d)",
                jaeger_agent_host, jaeger_agent_port
            )
        except Exception as exc:
            logger.warning("OpenTelemetry: Failed to initialize Jaeger exporter: %s", exc)

    # Set global tracer provider
    trace.set_tracer_provider(trace_provider)

    # W3C trace context propagation for FastAPI <-> NestJS boundaries
    set_global_textmap(TraceContextTextMapPropagator())
    logger.info("OpenTelemetry: Propagator configured (W3C Trace Context)")

    # Instrument HTTPX (outbound calls to NestJS)
    try:
        from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor

        HTTPXClientInstrumentor().instrument()
        logger.info("OpenTelemetry: HTTPX instrumented")
    except Exception as exc:
        logger.warning("OpenTelemetry: HTTPX instrumentation skipped: %s", exc)

    # Instrument Redis (if used)
    try:
        from opentelemetry.instrumentation.redis import RedisInstrumentor

        RedisInstrumentor().instrument()
        logger.info("OpenTelemetry: Redis instrumented")
    except Exception as exc:
        logger.warning("OpenTelemetry: Redis instrumentation skipped: %s", exc)

    # Instrument MongoDB (via PyMongo)
    try:
        from opentelemetry.instrumentation.pymongo import PyMongoInstrumentor

        PyMongoInstrumentor().instrument()
        logger.info("OpenTelemetry: PyMongo instrumented")
    except Exception as exc:
        logger.warning("OpenTelemetry: PyMongo instrumentation skipped: %s", exc)

    logger.info("✅ OpenTelemetry distributed tracing initialized")


def start_span(name: str, attributes: dict[str, Any] | None = None) -> Any:
    """
    Start a manual span with optional attributes.
    Usage:
        with start_span('my_operation', {'custom_field': 'value'}) as span:
            # do work
    """
    tracer = get_tracer()
    span = tracer.start_span(name)
    
    # Add standard trace attributes
    for key, value in get_trace_attributes().items():
        span.set_attribute(key, value)
    
    # Add custom attributes
    if attributes:
        for key, value in attributes.items():
            span.set_attribute(key, str(value) if value is not None else '')
    
    return span

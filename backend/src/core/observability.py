import logging
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Iterable, TypeVar

import sentry_sdk
from fastapi import FastAPI
from opentelemetry import metrics, trace
from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.httpx import HTTPXClientInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from pydantic import BaseModel
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader
from opentelemetry.sdk.resources import (
    DEPLOYMENT_ENVIRONMENT,
    SERVICE_NAME,
    SERVICE_VERSION,
    Resource,
)
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ParentBased, TraceIdRatioBased
from opentelemetry.trace import Span

from src.core.config import settings
from src.core.database import engine
from src.core.llm_tracing import get_langfuse_client


logger = logging.getLogger(__name__)
_configured = False
_providers: list[TracerProvider | MeterProvider] = []
_sqlalchemy_instrumentor = SQLAlchemyInstrumentor()
_fastapi_instrumentor = FastAPIInstrumentor()
_httpx_instrumentor = HTTPXClientInstrumentor()
_tracer = trace.get_tracer(__name__)
ModelT = TypeVar("ModelT", bound=BaseModel)


def _set_span_attributes(span: Span, attributes: dict[str, Any] | None) -> None:
    if not span or not span.is_recording() or not attributes:
        return

    for key, value in attributes.items():
        if value is None:
            continue
        span.set_attribute(key, value)


def set_current_span_attributes(attributes: dict[str, Any] | None) -> None:
    _set_span_attributes(trace.get_current_span(), attributes)


@contextmanager
def traced_span(
    span_name: str,
    *,
    attributes: dict[str, Any] | None = None,
) -> Iterator[Span]:
    with _tracer.start_as_current_span(span_name) as span:
        _set_span_attributes(span, attributes)
        yield span


def _build_resource() -> Resource:
    return Resource.create(
        {
            SERVICE_NAME: settings.OTEL_SERVICE_NAME,
            DEPLOYMENT_ENVIRONMENT: settings.ENVIRONMENT,
            SERVICE_VERSION: settings.OTEL_SERVICE_VERSION
            or f"2.0.0-{settings.API_VERSION}",
        }
    )


def _excluded_urls() -> str | None:
    paths = [path.strip() for path in settings.OTEL_EXCLUDED_URLS.split(",")]
    return ",".join(path for path in paths if path)


def _has_trace_export_endpoint() -> bool:
    return bool(
        settings.OTEL_EXPORTER_OTLP_ENDPOINT
        or settings.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT
    )


def _has_metric_export_endpoint() -> bool:
    return bool(
        settings.OTEL_EXPORTER_OTLP_ENDPOINT
        or settings.OTEL_EXPORTER_OTLP_METRICS_ENDPOINT
    )


def _server_request_hook(span: Span, scope: dict) -> None:
    if not span or not span.is_recording():
        return

    headers = {
        key.decode("latin-1").lower(): value.decode("latin-1")
        for key, value in scope.get("headers", [])
    }
    request_id = headers.get("x-request-id")
    if request_id:
        span.set_attribute("request.id", request_id)


def traced_model_validate_many(
    model_type: type[ModelT],
    items: Iterable[Any],
    *,
    span_name: str,
    attributes: dict[str, Any] | None = None,
) -> list[ModelT]:
    item_list = list(items)
    with _tracer.start_as_current_span(span_name) as span:
        _set_span_attributes(span, attributes)
        span.set_attribute("serialization.model", model_type.__name__)
        span.set_attribute("serialization.item_count", len(item_list))
        return [model_type.model_validate(item) for item in item_list]


def traced_model_validate(
    model_type: type[ModelT],
    item: Any,
    *,
    span_name: str,
    attributes: dict[str, Any] | None = None,
) -> ModelT:
    with _tracer.start_as_current_span(span_name) as span:
        _set_span_attributes(span, attributes)
        span.set_attribute("serialization.model", model_type.__name__)
        return model_type.model_validate(item)


def traced_model_dump_many(
    items: Iterable[BaseModel],
    *,
    span_name: str,
    attributes: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    item_list = list(items)
    with _tracer.start_as_current_span(span_name) as span:
        _set_span_attributes(span, attributes)
        span.set_attribute("serialization.item_count", len(item_list))
        if item_list:
            span.set_attribute("serialization.model", type(item_list[0]).__name__)
        return [item.model_dump(mode="json") for item in item_list]


def traced_model_dump(
    item: BaseModel,
    *,
    span_name: str,
    attributes: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with _tracer.start_as_current_span(span_name) as span:
        _set_span_attributes(span, attributes)
        span.set_attribute("serialization.model", type(item).__name__)
        return item.model_dump(mode="json")


def configure_observability(app: FastAPI) -> None:
    global _configured

    if _configured or not settings.OTEL_ENABLED:
        return

    traces_enabled = _has_trace_export_endpoint()
    metrics_enabled = _has_metric_export_endpoint()
    if not traces_enabled and not metrics_enabled:
        return

    if traces_enabled:
        tracer_provider = TracerProvider(
            resource=_build_resource(),
            sampler=ParentBased(TraceIdRatioBased(settings.OTEL_TRACES_SAMPLER_ARG)),
        )
        # OTLPSpanExporter reads standard OTEL_* endpoint and auth env vars.
        tracer_provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
        trace.set_tracer_provider(tracer_provider)
        _providers.append(tracer_provider)

        _sqlalchemy_instrumentor.instrument(
            engine=engine.sync_engine,
            tracer_provider=tracer_provider,
        )
        _fastapi_instrumentor.instrument_app(
            app,
            tracer_provider=tracer_provider,
            excluded_urls=_excluded_urls(),
            server_request_hook=_server_request_hook,
        )
        _httpx_instrumentor.instrument(tracer_provider=tracer_provider)

    if metrics_enabled:
        metric_reader = PeriodicExportingMetricReader(
            OTLPMetricExporter(),
            export_interval_millis=settings.OTEL_METRIC_EXPORT_INTERVAL_MILLIS,
        )
        meter_provider = MeterProvider(
            resource=_build_resource(),
            metric_readers=[metric_reader],
        )
        metrics.set_meter_provider(meter_provider)
        _providers.append(meter_provider)
        from src.core.cache_metrics import register_response_cache_metrics
        from src.core.http_cache import response_cache

        register_response_cache_metrics(response_cache)

    _configured = True


def _flush_langfuse() -> None:
    if client := get_langfuse_client():
        client.flush()


def shutdown_observability() -> None:
    """Flush telemetry; Uvicorn re-raises SIGTERM on exit, so atexit hooks never run."""
    steps = [provider.shutdown for provider in _providers]
    _providers.clear()
    for step in (*steps, _flush_langfuse, sentry_sdk.flush):
        try:
            step()
        except Exception:
            logger.warning("Telemetry shutdown step failed", exc_info=True)

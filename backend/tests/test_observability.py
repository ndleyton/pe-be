from src.core import observability
from src.core.observability import (
    _excluded_urls,
    _has_metric_export_endpoint,
    _has_trace_export_endpoint,
    _server_request_hook,
)


class _SpanStub:
    def __init__(self):
        self.attributes = {}

    def is_recording(self):
        return True

    def set_attribute(self, key, value):
        self.attributes[key] = value


def test_excluded_urls_splits_and_trims(monkeypatch):
    monkeypatch.setattr(
        "src.core.observability.settings.OTEL_EXCLUDED_URLS",
        "/health, /metrics ,",
    )

    assert _excluded_urls() == "/health,/metrics"


def test_server_request_hook_sets_request_id():
    span = _SpanStub()
    scope = {"headers": [(b"x-request-id", b"req-123")]}

    _server_request_hook(span, scope)

    assert span.attributes["request.id"] == "req-123"


def test_has_trace_export_endpoint_uses_shared_or_trace_specific(monkeypatch):
    monkeypatch.setattr(
        "src.core.observability.settings.OTEL_EXPORTER_OTLP_ENDPOINT", ""
    )
    monkeypatch.setattr(
        "src.core.observability.settings.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", ""
    )
    assert _has_trace_export_endpoint() is False

    monkeypatch.setattr(
        "src.core.observability.settings.OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "https://otel.example/v1/traces",
    )
    assert _has_trace_export_endpoint() is True


def test_has_metric_export_endpoint_uses_shared_or_metric_specific(monkeypatch):
    monkeypatch.setattr(
        "src.core.observability.settings.OTEL_EXPORTER_OTLP_ENDPOINT", ""
    )
    monkeypatch.setattr(
        "src.core.observability.settings.OTEL_EXPORTER_OTLP_METRICS_ENDPOINT", ""
    )
    assert _has_metric_export_endpoint() is False

    monkeypatch.setattr(
        "src.core.observability.settings.OTEL_EXPORTER_OTLP_METRICS_ENDPOINT",
        "https://otel.example/v1/metrics",
    )
    assert _has_metric_export_endpoint() is True


def test_shutdown_flushes_every_provider_once(monkeypatch):
    calls = []

    class _Provider:
        def __init__(self, name, error=None):
            self.name, self.error = name, error

        def shutdown(self):
            calls.append(self.name)
            if self.error:
                raise self.error

    class _Langfuse:
        def flush(self):
            calls.append("langfuse")

    monkeypatch.setattr(
        observability,
        "_providers",
        [_Provider("traces", RuntimeError("exporter down")), _Provider("metrics")],
    )
    monkeypatch.setattr(observability, "get_langfuse_client", _Langfuse)
    monkeypatch.setattr(
        observability.sentry_sdk, "flush", lambda: calls.append("sentry")
    )

    observability.shutdown_observability()
    assert calls == ["traces", "metrics", "langfuse", "sentry"]

    calls.clear()
    observability.shutdown_observability()
    assert calls == ["langfuse", "sentry"]


async def test_app_lifespan_shuts_down_observability(monkeypatch):
    from src import main

    calls = []
    monkeypatch.setattr(main, "shutdown_observability", lambda: calls.append(True))
    async with main.lifespan(main.app):
        assert calls == []
    assert calls == [True]

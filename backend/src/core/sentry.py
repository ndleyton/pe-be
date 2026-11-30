from typing import Any

import sentry_sdk

from src.core.config import settings


def _scrub_event(event: dict[str, Any], _hint: dict[str, Any]) -> dict[str, Any]:
    """Drop user data that Sentry's PII defaults still let through."""
    for exception in event.get("exception", {}).get("values", []):
        # Later lines hold SQL parameters, Postgres DETAIL and Pydantic input values.
        exception["value"] = (exception.get("value") or "").split("\n", 1)[0]
    # Keep the log template, not its interpolated arguments.
    logentry = event.get("logentry", {})
    logentry.pop("formatted", None)
    logentry.pop("params", None)
    # OAuth callbacks carry the authorization code in the query string.
    event.get("request", {}).pop("query_string", None)
    return event


def configure_sentry() -> None:
    if not settings.SENTRY_DSN:
        return

    sentry_sdk.init(
        dsn=settings.SENTRY_DSN,
        environment=settings.ENVIRONMENT,
        release=settings.OTEL_SERVICE_VERSION or None,
        before_send=_scrub_event,
        send_default_pii=False,
        include_local_variables=False,
        max_request_body_size="never",
        max_breadcrumbs=0,
        # No Sentry trace headers on outgoing calls (Gemini, Cloudflare, ...).
        trace_propagation_targets=[],
    )

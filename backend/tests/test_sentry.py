import logging
from uuid import uuid4

import pytest
import sentry_sdk
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sentry_sdk.envelope import Envelope
from sentry_sdk.transport import Transport

from src.core import sentry

# Random, so it cannot appear in the source context lines Sentry attaches.
SECRET = uuid4().hex


class _CaptureTransport(Transport):
    def __init__(self):
        super().__init__()
        self.events = []

    def capture_envelope(self, envelope: Envelope) -> None:
        if event := envelope.get_event():
            self.events.append(event)


@pytest.fixture
def events(monkeypatch):
    transport = _CaptureTransport()
    real_init = sentry_sdk.init
    monkeypatch.setattr(sentry.settings, "SENTRY_DSN", "https://key@sentry.invalid/1")
    monkeypatch.setattr(
        sentry.sentry_sdk, "init", lambda **kw: real_init(transport=transport, **kw)
    )
    sentry.configure_sentry()
    yield transport.events
    real_init(dsn="")


def test_unhandled_error_is_reported_without_user_data(events):
    app = FastAPI()

    @app.post("/boom")
    async def boom(body: dict):
        raise RuntimeError(f"Exercise type not found: {SECRET}")

    response = TestClient(app, raise_server_exceptions=False).post(
        f"/boom?code={SECRET}",
        json={"password": SECRET},
        headers={"Authorization": f"Bearer {SECRET}", "Cookie": f"s={SECRET}"},
    )

    assert response.status_code == 500
    assert len(events) == 1
    assert events[0]["exception"]["values"][-1]["value"] == "[Filtered]"
    assert events[0]["exception"]["values"][-1]["type"] == "RuntimeError"
    assert SECRET not in str(events)
    assert "sentry-trace" not in events[0]["request"]["headers"]


def test_error_log_keeps_template_only(events):
    logging.getLogger("test").error("failed for %s", SECRET)

    assert events[0]["logentry"] == {"message": "failed for %s"}
    assert SECRET not in str(events)


def test_sentry_disabled_without_dsn(monkeypatch):
    monkeypatch.setattr(sentry.settings, "SENTRY_DSN", "")
    monkeypatch.setattr(
        sentry.sentry_sdk, "init", lambda **_: pytest.fail("should not init")
    )
    sentry.configure_sentry()

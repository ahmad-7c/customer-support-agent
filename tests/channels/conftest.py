"""Fixtures for the web chat: a real app, a FakeModel-backed service, real Postgres."""

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from typing import Any

import pytest
from pydantic import SecretStr

from tests.agent.fakes import FakeModel, Say
from tests.conversations.conftest import SECRET, World, world  # noqa: F401


def new_client_id() -> str:
    """A well-formed widget id: 32 url-safe characters."""
    return uuid.uuid4().hex


def make_settings(**overrides: Any) -> Any:
    from support_agent.config import Settings

    return Settings(
        database_url=SecretStr("postgresql+psycopg://x:y@localhost/z_test"),
        user_key_secret=SecretStr(SECRET),
        _env_file=None,
        **overrides,
    )


@dataclass
class Web:
    world: World
    model: FakeModel
    make_client: Callable[..., Any]

    @property
    def client(self) -> Any:
        return self.make_client()


@pytest.fixture
def web(world: World) -> Iterator[Web]:  # noqa: F811
    """`make_client(model=None, service=None, **settings)` builds a fresh app and TestClient."""
    from fastapi.testclient import TestClient

    from support_agent.api.main import create_app
    from support_agent.api.wiring import get_conversation_service
    from support_agent.config import get_settings

    default_model = FakeModel([Say("Hello from the shop assistant.")] * 20)
    apps: list[Any] = []

    def make_client(
        model: FakeModel | None = None, service: Any = None, **settings_overrides: Any
    ) -> Any:
        settings = make_settings(**settings_overrides)
        svc = service if service is not None else world.make_service(model or default_model)
        application = create_app(docs_enabled=False, settings=settings)
        application.dependency_overrides[get_conversation_service] = lambda: svc
        application.dependency_overrides[get_settings] = lambda: settings
        apps.append(application)
        return TestClient(application)

    yield Web(world, default_model, make_client)
    for application in apps:
        application.dependency_overrides.clear()


def parse_sse(body: str) -> list[tuple[str, Any]]:
    """Turn an SSE body into [(event, data)] with data JSON-decoded."""
    import json

    events: list[tuple[str, Any]] = []
    for block in body.strip().split("\n\n"):
        name, data = "", ""
        for line in block.splitlines():
            if line.startswith("event:"):
                name = line.removeprefix("event:").strip()
            elif line.startswith("data:"):
                data = line.removeprefix("data:").strip()
        if name:
            events.append((name, json.loads(data) if data else None))
    return events


# --- WhatsApp (M8) ---------------------------------------------------------------------------

WA_SECRET = "test-wasender-webhook-secret"  # noqa: S105 (fake test value)
WA_API_KEY = "test-wasender-api-key-0123456789"  # noqa: S105 (fake test value)
WA_PHONE = "15551234567"
ADMIN_TOKEN = "test-admin-token-123"  # noqa: S105 (fake test value)


class FakeSender:
    """Stands in for the WaSender send queue: records what would have been sent."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, str]] = []
        self.enqueued: list[tuple[str, str]] = []
        self.fail = False

    async def send(self, to: str, text: str) -> None:
        if self.fail:
            raise RuntimeError("send failed")
        self.sent.append((to, text))

    def enqueue(self, to: str, text: str) -> None:
        self.enqueued.append((to, text))


def wa_payload(
    *,
    message_id: str | None = None,
    phone: str = WA_PHONE,
    text: str | None = "Where is my parcel?",
    from_me: bool = False,
    event: str = "messages-personal.received",
    timestamp: float | None = None,
    remote_jid: str | None = None,
) -> dict[str, Any]:
    import time

    message: dict[str, Any] = {
        "key": {
            "id": message_id or uuid.uuid4().hex,
            "fromMe": from_me,
            "remoteJid": f"{phone}@s.whatsapp.net" if remote_jid is None else remote_jid,
            "cleanedSenderPn": phone,
        }
    }
    if text is not None:
        message["messageBody"] = text
    return {
        "event": event,
        "timestamp": int(time.time()) if timestamp is None else timestamp,
        "data": {"messages": message},
    }


def wait_for(predicate: Callable[[], bool], timeout: float = 5.0) -> bool:
    """The webhook answers first and works in the background: poll until the work shows up."""
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


@dataclass
class WhatsApp:
    web: Web
    sender: FakeSender
    make_client: Callable[..., Any]

    @property
    def world(self) -> World:
        return self.web.world

    @property
    def model(self) -> FakeModel:
        return self.web.model

    def post(self, payload: Any, secret: str | None = WA_SECRET, client: Any = None) -> Any:
        headers = {"X-Webhook-Signature": secret} if secret is not None else {}
        return (client or self.make_client()).post(
            "/webhooks/whatsapp", json=payload, headers=headers
        )


@pytest.fixture
def whatsapp(web: Web) -> Iterator[WhatsApp]:
    """`make_client(model=None, secret=WA_SECRET, **settings)`: an app wired to a FakeSender."""
    from support_agent.channels import whatsapp as wa

    sender = FakeSender()

    def make_client(
        model: FakeModel | None = None, secret: str | None = WA_SECRET, **settings: Any
    ) -> Any:
        client = web.make_client(
            model=model,
            wasender_webhook_secret=SecretStr(secret) if secret else None,
            wasender_api_key=SecretStr(WA_API_KEY),
            admin_api_token=SecretStr(ADMIN_TOKEN),
            **settings,
        )
        app = client.app
        app.dependency_overrides[wa.get_wa_sender] = lambda: sender
        app.dependency_overrides[wa.get_wa_session_factory] = lambda: web.world.factory
        return client

    try:
        yield WhatsApp(web, sender, make_client)
    finally:
        web.world.execute("DELETE FROM whatsapp_events")
        web.world.execute("DELETE FROM whatsapp_contacts")

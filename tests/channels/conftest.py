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

"""Interactive API docs list every admin route, so they are off unless explicitly enabled."""

import pytest
from fastapi.testclient import TestClient

from support_agent.api.main import create_app

DOC_PATHS = ["/docs", "/redoc", "/openapi.json"]


@pytest.mark.parametrize("path", DOC_PATHS)
def test_docs_hidden_when_disabled(path: str) -> None:
    assert TestClient(create_app(docs_enabled=False)).get(path).status_code == 404


@pytest.mark.parametrize("path", DOC_PATHS)
def test_docs_served_when_enabled(path: str) -> None:
    assert TestClient(create_app(docs_enabled=True)).get(path).status_code == 200

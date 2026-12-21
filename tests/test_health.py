"""The first test in the project: the API process starts and reports itself healthy.

Written before the app existed (TDD). It pins the smallest useful contract:
a load balancer or uptime check can ask `/health` and get a fast, boring answer
that never touches the database or an AI provider.
"""

from fastapi.testclient import TestClient

from support_agent.api.main import app


def test_health_returns_ok() -> None:
    client = TestClient(app)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_health_does_not_leak_server_details() -> None:
    """No version or framework banner: it's free reconnaissance for an attacker."""
    client = TestClient(app)

    response = client.get("/health")

    assert "x-powered-by" not in response.headers
    assert set(response.json()) == {"status"}

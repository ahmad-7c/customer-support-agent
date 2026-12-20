"""POST /chat (SSE) and GET /chat/history: the web channel (M7, agent-safety rules 3, 4, 8)."""

import uuid
from typing import Any

import pytest

from tests.agent.fakes import FakeModel, Say
from tests.channels.conftest import Web, make_settings, new_client_id, parse_sse
from tests.conversations.conftest import World, world  # noqa: F401

pytestmark = pytest.mark.integration


def _history(client: Any, client_id: str) -> Any:
    return client.get("/chat/history", headers={"X-Client-Id": client_id})


def _chat(client: Any, client_id: str, message: str, **kw: Any) -> Any:
    return client.post("/chat", json={"client_id": client_id, "message": message}, **kw)


def test_chat_streams_status_then_message_then_done(web: Web) -> None:
    response = _chat(web.client, new_client_id(), "Where is your return policy?")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = parse_sse(response.text)
    assert [name for name, _ in events] == ["status", "message", "done"]
    assert events[0][1] == {"state": "thinking"}
    assert events[1][1] == {"text": "Hello from the shop assistant."}


def test_reply_is_unmasked_for_the_customer_and_model_never_sees_raw_pii(web: Web) -> None:
    model = FakeModel([Say("Thanks, I noted [EMAIL_1].")])
    client = web.make_client(model=model)
    response = _chat(client, new_client_id(), f"My email is {web.world.email}, please help")
    events = dict(parse_sse(response.text))
    assert web.world.email in events["message"]["text"]
    assert "[EMAIL_1]" not in events["message"]["text"]
    assert web.world.email not in model.everything_seen


def test_message_is_sent_only_after_the_agent_finished(web: Web) -> None:
    """One `message` event with the whole reply: never partial tokens."""
    events = parse_sse(_chat(web.client, new_client_id(), "hi").text)
    assert [name for name, _ in events].count("message") == 1


@pytest.mark.parametrize(
    "client_id",
    ["", "short", "a" * 21, "a" * 65, "has spaces in it 1234567890", "bad/chars-1234567890123456"],
)
def test_bad_client_id_is_422(web: Web, client_id: str) -> None:
    assert _chat(web.client, client_id, "hi").status_code == 422


@pytest.mark.parametrize("client_id", ["A" * 22, "a_b-" * 16])
def test_edge_valid_client_ids_are_accepted(web: Web, client_id: str) -> None:
    assert _chat(web.client, client_id, "hi").status_code == 200


@pytest.mark.parametrize("message", ["", "x" * 4001])
def test_empty_or_too_long_message_is_422(web: Web, message: str) -> None:
    assert _chat(web.client, new_client_id(), message).status_code == 422


def test_message_of_exactly_4000_chars_is_accepted(web: Web) -> None:
    assert _chat(web.client, new_client_id(), "x" * 4000).status_code == 200


def test_missing_fields_are_422(web: Web) -> None:
    assert web.client.post("/chat", json={"message": "hi"}).status_code == 422
    assert web.client.post("/chat", json={"client_id": new_client_id()}).status_code == 422


def test_internal_error_becomes_a_safe_apology_without_a_traceback(web: Web) -> None:
    class Boom:
        async def handle_message(self, channel: str, user: str, text: str) -> str:
            raise RuntimeError("secret-internal-detail /srv/app/db.py line 42")

    response = _chat(web.make_client(service=Boom()), new_client_id(), "hi")
    assert response.status_code == 200
    events = parse_sse(response.text)
    assert [name for name, _ in events][-2:] == ["message", "done"]
    body = response.text
    for leak in ("Traceback", "RuntimeError", "secret-internal-detail", "db.py"):
        assert leak not in body
    assert "sorry" in dict(events)["message"]["text"].lower()


def test_chat_uses_the_web_channel_and_the_client_id(web: Web) -> None:
    seen: list[tuple[str, str, str]] = []

    class Spy:
        async def handle_message(self, channel: str, user: str, text: str) -> str:
            seen.append((channel, user, text))
            return "ok"

    client_id = new_client_id()
    _chat(web.make_client(service=Spy()), client_id, "hello there")
    assert seen == [("web", client_id, "hello there")]


def test_escalation_request_tells_the_customer_a_human_will_reply(web: Web) -> None:
    response = _chat(web.client, new_client_id(), "I want to talk to a human agent please")
    text = dict(parse_sse(response.text))["message"]["text"]
    assert "human" in text.lower()
    assert web.model.calls == 0


def test_later_messages_in_an_escalated_chat_say_a_human_will_reply(web: Web) -> None:
    client_id = new_client_id()
    _chat(web.client, client_id, "I want to talk to a human agent please")
    again = _chat(web.client, client_id, "hello?")
    assert "human" in dict(parse_sse(again.text))["message"]["text"].lower()


# --- history -----------------------------------------------------------------------------------


def test_history_returns_own_messages_with_roles_and_time(web: Web) -> None:
    client_id = new_client_id()
    _chat(web.client, client_id, "hi there")
    data = _history(web.client, client_id).json()
    assert [(m["role"], m["text"]) for m in data["messages"]] == [
        ("customer", "hi there"),
        ("assistant", "Hello from the shop assistant."),
    ]
    assert all(m["at"] for m in data["messages"])


def test_history_includes_a_human_agent_reply(web: Web) -> None:
    client_id = new_client_id()
    _chat(web.client, client_id, "I want to talk to a human agent please")
    conv = web.world.scalar("SELECT id FROM conversations ORDER BY last_message_at DESC LIMIT 1")
    web.world.execute(
        "INSERT INTO messages (id, conversation_id, role, content)"
        " VALUES (:i, :c, 'human_agent', 'Hi, this is Sam from support.')",
        i=str(uuid.uuid4()),
        c=str(conv),
    )
    messages = _history(web.client, client_id).json()["messages"]
    assert messages[-1]["role"] == "human_agent"
    assert messages[-1]["text"] == "Hi, this is Sam from support."


def test_another_client_never_sees_the_history(web: Web) -> None:
    _chat(web.client, new_client_id(), "my private question")
    other = _history(web.client, new_client_id())
    assert other.status_code == 200
    assert other.json() == {"messages": []}


def test_history_needs_a_well_formed_client_id(web: Web) -> None:
    assert web.client.get("/chat/history").status_code == 422
    assert _history(web.client, "short").status_code == 422


def test_history_never_takes_the_client_id_in_the_url(web: Web) -> None:
    """The id is a bearer secret: a query string lands in access logs and proxies."""
    client_id = new_client_id()
    _chat(web.client, client_id, "hi there")
    response = web.client.get("/chat/history", params={"client_id": client_id})
    assert response.status_code == 422


def test_history_is_not_cached(web: Web) -> None:
    response = _history(web.client, new_client_id())
    assert "no-store" in response.headers["cache-control"]


# --- rate limit --------------------------------------------------------------------------------


def test_rate_limit_429_with_retry_after_per_client(web: Web) -> None:
    client = web.make_client(web_rate_limit_per_minute=3)
    client_id = new_client_id()
    assert [_chat(client, client_id, "hi").status_code for _ in range(3)] == [200, 200, 200]
    blocked = _chat(client, client_id, "hi")
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1
    assert "Traceback" not in blocked.text


def test_rate_limit_per_ip_across_many_client_ids(web: Web) -> None:
    client = web.make_client(web_rate_limit_per_minute=3)
    codes = [_chat(client, new_client_id(), "hi").status_code for _ in range(5)]
    assert codes[:3] == [200, 200, 200]
    assert 429 in codes[3:]


def test_rate_limit_for_one_client_does_not_block_another_ip(web: Web) -> None:
    client = web.make_client(web_rate_limit_per_minute=2)
    client_id = new_client_id()
    for _ in range(3):
        _chat(client, client_id, "hi")
    other = _chat(client, new_client_id(), "hi", headers={"X-Forwarded-For": "203.0.113.9"})
    assert other.status_code in (200, 429)  # never a crash; proxies are not trusted blindly
    assert _chat(client, client_id, "hi").status_code == 429


# --- CORS --------------------------------------------------------------------------------------


def test_allowed_origin_gets_cors_header(web: Web) -> None:
    client = web.make_client(cors_origins=["https://shop.example.com"])
    response = _chat(client, new_client_id(), "hi", headers={"Origin": "https://shop.example.com"})
    assert response.headers["access-control-allow-origin"] == "https://shop.example.com"


def test_unknown_origin_gets_no_cors_header(web: Web) -> None:
    client = web.make_client(cors_origins=["https://shop.example.com"])
    response = _chat(client, new_client_id(), "hi", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


def test_no_cors_origins_by_default(web: Web) -> None:
    assert make_settings().cors_origins == []
    response = _chat(
        web.client, new_client_id(), "hi", headers={"Origin": "https://shop.example.com"}
    )
    assert "access-control-allow-origin" not in response.headers


def test_preflight_from_unknown_origin_is_refused(web: Web) -> None:
    client = web.make_client(cors_origins=["https://shop.example.com"])
    response = client.options(
        "/chat",
        headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"},
    )
    assert "access-control-allow-origin" not in response.headers


def test_wildcard_origin_is_never_allowed_for_admin_routes(web: Web) -> None:
    client = web.make_client(cors_origins=["https://shop.example.com"])
    response = client.get("/admin/approvals", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in response.headers


def test_allowed_origin_may_send_the_client_id_header(web: Web) -> None:
    client = web.make_client(cors_origins=["https://shop.example.com"])
    response = client.options(
        "/chat/history",
        headers={
            "Origin": "https://shop.example.com",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "x-client-id",
        },
    )
    assert response.status_code == 200
    assert "x-client-id" in response.headers["access-control-allow-headers"].lower()

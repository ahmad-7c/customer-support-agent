"""WhatsApp webhook (M8, agent-safety rule 7): authenticated, filtered, deduplicated, private."""

import logging
import time
from typing import Any

import pytest
from pydantic import SecretStr

from tests.agent.fakes import FakeModel, Say
from tests.channels.conftest import WA_API_KEY, WA_PHONE, WA_SECRET, WhatsApp, wa_payload, wait_for

pytestmark = pytest.mark.integration

REPLY = "Your parcel is on its way."
MESSAGE = "Where is my parcel zebra-quartz?"


def _model() -> FakeModel:
    return FakeModel([Say(REPLY)] * 10)


# --- settings ----------------------------------------------------------------------------------


def test_settings_defaults_and_blank_keys() -> None:
    from tests.channels.conftest import make_settings

    settings = make_settings()
    assert settings.wasender_api_key is None
    assert settings.wasender_webhook_secret is None
    assert settings.wasender_base_url == "https://www.wasenderapi.com"
    assert settings.whatsapp_min_send_interval_seconds == 5.0
    assert settings.whatsapp_max_event_age_seconds == 300
    blank = make_settings(wasender_api_key=SecretStr(""), wasender_webhook_secret=SecretStr(" "))
    assert blank.wasender_api_key is None
    assert blank.wasender_webhook_secret is None
    assert WA_API_KEY not in repr(make_settings(wasender_api_key=SecretStr(WA_API_KEY)))


# --- authentication ----------------------------------------------------------------------------


def test_503_when_no_secret_is_configured(whatsapp: WhatsApp) -> None:
    client = whatsapp.make_client(secret=None)
    resp = whatsapp.post(wa_payload(), secret="anything", client=client)  # noqa: S106
    assert resp.status_code == 503
    assert whatsapp.model.calls == 0


def test_401_without_signature_header(whatsapp: WhatsApp) -> None:
    resp = whatsapp.post(wa_payload(), secret=None)
    assert resp.status_code == 401
    assert whatsapp.model.calls == 0
    assert whatsapp.sender.sent == []


@pytest.mark.parametrize("wrong", ["wrong", WA_SECRET + "x", WA_SECRET[:-1], ""])
def test_401_with_wrong_signature(whatsapp: WhatsApp, wrong: str) -> None:
    resp = whatsapp.post(wa_payload(), secret=wrong)
    assert resp.status_code == 401
    assert whatsapp.model.calls == 0
    assert WA_SECRET not in resp.text


def test_bad_signature_is_checked_before_the_body_is_parsed(whatsapp: WhatsApp) -> None:
    resp = whatsapp.make_client().post(
        "/webhooks/whatsapp", content=b"not json", headers={"X-Webhook-Signature": "wrong"}
    )
    assert resp.status_code == 401


# --- the happy path ----------------------------------------------------------------------------


def test_personal_message_is_accepted_then_answered_in_the_background(
    whatsapp: WhatsApp,
) -> None:
    model = _model()
    resp = whatsapp.post(wa_payload(text=MESSAGE), client=whatsapp.make_client(model=model))
    assert resp.status_code == 200
    assert resp.json() == {"status": "accepted"}
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    assert whatsapp.sender.sent == [(f"+{WA_PHONE}", REPLY)]
    assert model.calls == 1
    assert "zebra-quartz" in model.everything_seen


def test_conversation_uses_the_whatsapp_channel_and_a_hashed_key(whatsapp: WhatsApp) -> None:
    whatsapp.post(wa_payload(text=MESSAGE), client=whatsapp.make_client(model=_model()))
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    rows = whatsapp.world.rows("SELECT channel, user_key FROM conversations")
    assert [r[0] for r in rows] == ["whatsapp"]
    assert WA_PHONE not in rows[0][1]


# --- things that must be ignored ---------------------------------------------------------------


@pytest.mark.parametrize(
    "payload",
    [
        wa_payload(from_me=True),
        wa_payload(event="messages.upsert"),
        wa_payload(event="messages.received"),
        wa_payload(event="messages-group.received"),
        wa_payload(text=None),
        wa_payload(text=""),
        wa_payload(text="   "),
        wa_payload(timestamp=int(time.time()) - 301),
        wa_payload(timestamp=int(time.time()) + 3600),
        wa_payload(remote_jid="120363000000000000@g.us"),
        wa_payload(remote_jid="status@broadcast"),
        wa_payload(remote_jid="120363000000000000@newsletter"),
        wa_payload(remote_jid="15559999999@s.whatsapp.net"),
        wa_payload(remote_jid=""),
        wa_payload(phone="١٥٥٥١٢٣٤٥٦٧"),
    ],
    ids=[
        "from-me",
        "upsert",
        "messages-received",
        "group",
        "no-text",
        "empty-text",
        "blank-text",
        "stale",
        "future",
        "group-jid",
        "status-broadcast",
        "newsletter",
        "jid-does-not-match-sender",
        "blank-jid",
        "non-ascii-digits",
    ],
)
def test_ignored_events_never_reach_the_model(whatsapp: WhatsApp, payload: dict[str, Any]) -> None:
    model = _model()
    resp = whatsapp.post(payload, client=whatsapp.make_client(model=model))
    assert resp.status_code == 200
    assert resp.json() == {"status": "ignored"}
    time.sleep(0.2)
    assert model.calls == 0
    assert whatsapp.sender.sent == []
    assert whatsapp.world.scalar("SELECT count(*) FROM conversations") == 0


def test_linked_id_chat_is_answered_on_the_sender_number(whatsapp: WhatsApp) -> None:
    payload = wa_payload(remote_jid="123456789012345@lid")
    resp = whatsapp.post(payload, client=whatsapp.make_client(model=_model()))
    assert resp.json() == {"status": "accepted"}
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    assert whatsapp.sender.sent == [(f"+{WA_PHONE}", REPLY)]


def test_short_webhook_secret_keeps_the_endpoint_off(whatsapp: WhatsApp) -> None:
    short = "only-15-chars.."  # noqa: S105 (fake test value)
    client = whatsapp.make_client(model=_model(), secret=short)
    resp = whatsapp.post(wa_payload(), secret=short, client=client)
    assert resp.status_code == 503
    assert whatsapp.sender.sent == []


def test_deeply_nested_json_is_400_not_500(whatsapp: WhatsApp) -> None:
    resp = whatsapp.make_client(model=_model()).post(
        "/webhooks/whatsapp",
        content=b"[" * 60_000,
        headers={"X-Webhook-Signature": WA_SECRET, "Content-Type": "application/json"},
    )
    assert resp.status_code == 400


@pytest.mark.parametrize("value", ["Infinity", "-Infinity", "NaN"])
def test_non_finite_timestamp_is_ignored(whatsapp: WhatsApp, value: str) -> None:
    import json

    body = json.dumps(wa_payload(timestamp=0)).replace('"timestamp": 0', f'"timestamp": {value}')
    model = _model()
    resp = whatsapp.make_client(model=model).post(
        "/webhooks/whatsapp",
        content=body.encode(),
        headers={"X-Webhook-Signature": WA_SECRET, "Content-Type": "application/json"},
    )
    assert resp.json() == {"status": "ignored"}
    time.sleep(0.2)
    assert model.calls == 0


def test_event_age_limit_comes_from_settings(whatsapp: WhatsApp) -> None:
    client = whatsapp.make_client(model=_model(), whatsapp_max_event_age_seconds=1000)
    resp = whatsapp.post(wa_payload(timestamp=int(time.time()) - 600), client=client)
    assert resp.json() == {"status": "accepted"}


def test_duplicate_message_id_is_processed_once(whatsapp: WhatsApp) -> None:
    model = _model()
    client = whatsapp.make_client(model=model)
    payload = wa_payload(message_id="dup-1")
    first = whatsapp.post(payload, client=client)
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    second = whatsapp.post(payload, client=client)
    assert first.json() == {"status": "accepted"}
    assert second.status_code == 200
    assert second.json() == {"status": "ignored"}
    time.sleep(0.2)
    assert model.calls == 1
    assert len(whatsapp.sender.sent) == 1
    assert whatsapp.world.scalar("SELECT count(*) FROM whatsapp_events") == 1


def test_different_message_ids_are_each_processed(whatsapp: WhatsApp) -> None:
    model = _model()
    client = whatsapp.make_client(model=model)
    whatsapp.post(wa_payload(message_id="m-1"), client=client)
    assert wait_for(lambda: len(whatsapp.sender.sent) == 1)
    whatsapp.post(wa_payload(message_id="m-2"), client=client)
    assert wait_for(lambda: len(whatsapp.sender.sent) == 2)


def test_oversize_body_is_413(whatsapp: WhatsApp) -> None:
    big = wa_payload(text="x" * 70_000)
    resp = whatsapp.post(big, client=whatsapp.make_client(model=_model()))
    assert resp.status_code == 413
    assert whatsapp.model.calls == 0


@pytest.mark.parametrize("body", [b"not json", b"[]", b'{"event": 5}', b"{}"])
def test_malformed_bodies_never_crash(whatsapp: WhatsApp, body: bytes) -> None:
    resp = whatsapp.make_client(model=_model()).post(
        "/webhooks/whatsapp",
        content=body,
        headers={"X-Webhook-Signature": WA_SECRET, "Content-Type": "application/json"},
    )
    assert resp.status_code in (200, 400, 422)
    assert resp.status_code != 200 or resp.json() == {"status": "ignored"}
    assert whatsapp.sender.sent == []


# --- privacy -----------------------------------------------------------------------------------


def test_raw_phone_is_stored_only_in_whatsapp_contacts(whatsapp: WhatsApp) -> None:
    whatsapp.post(wa_payload(text=MESSAGE), client=whatsapp.make_client(model=_model()))
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    service = whatsapp.world.make_service(_model())
    contact = whatsapp.world.rows("SELECT user_key, phone_e164 FROM whatsapp_contacts")
    assert contact == [(service.user_key(WA_PHONE), f"+{WA_PHONE}")]
    columns = whatsapp.world.rows(
        "SELECT table_name, column_name FROM information_schema.columns"
        " WHERE table_schema = 'public' AND table_name <> 'whatsapp_contacts'"
        " AND data_type IN ('text', 'character varying', 'json', 'jsonb')"
    )
    assert columns
    for table, column in columns:
        hits = whatsapp.world.scalar(
            f'SELECT count(*) FROM "{table}" WHERE "{column}"::text LIKE :p',  # noqa: S608
            p=f"%{WA_PHONE}%",
        )
        assert hits == 0, f"raw phone found in {table}.{column}"


def test_model_never_sees_the_raw_phone(whatsapp: WhatsApp) -> None:
    model = _model()
    whatsapp.post(wa_payload(text=MESSAGE), client=whatsapp.make_client(model=model))
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    assert WA_PHONE not in model.everything_seen


def test_phone_and_text_are_never_logged(
    whatsapp: WhatsApp, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    client = whatsapp.make_client(model=_model())
    whatsapp.post(wa_payload(text=MESSAGE), client=client)
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    whatsapp.post(wa_payload(text=MESSAGE, from_me=True), client=client)
    whatsapp.post(wa_payload(text=MESSAGE), secret="wrong", client=client)  # noqa: S106
    assert WA_PHONE not in caplog.text
    assert "zebra-quartz" not in caplog.text
    assert WA_SECRET not in caplog.text
    assert WA_API_KEY not in caplog.text


def test_failed_send_is_contained_and_logs_no_pii(
    whatsapp: WhatsApp, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    whatsapp.sender.fail = True
    resp = whatsapp.post(wa_payload(text=MESSAGE), client=whatsapp.make_client(model=_model()))
    assert resp.status_code == 200
    assert wait_for(lambda: whatsapp.model.calls >= 0)
    time.sleep(0.3)
    assert WA_PHONE not in caplog.text
    assert "zebra-quartz" not in caplog.text
    ok = whatsapp.post(wa_payload(text=MESSAGE), client=whatsapp.make_client(model=_model()))
    assert ok.status_code == 200

"""WhatsApp delivery (M8): escalation notes and human-agent replies reach the right phone."""

import asyncio
from typing import Any

import pytest

from tests.agent.fakes import FakeModel, Say
from tests.channels.conftest import (
    ADMIN_TOKEN,
    WA_PHONE,
    WhatsApp,
    wa_payload,
    wait_for,
)

pytestmark = pytest.mark.integration

AUTH = {"X-Admin-Token": ADMIN_TOKEN}


def _model() -> FakeModel:
    return FakeModel([Say("Happy to help.")] * 10)


def _conversation_id(whatsapp: WhatsApp) -> str:
    assert wait_for(lambda: bool(whatsapp.world.rows("SELECT id FROM conversations")))
    return str(
        whatsapp.world.scalar(
            "SELECT id FROM conversations WHERE channel = 'whatsapp' ORDER BY created_at DESC"
        )
    )


def _client_with_notifier(whatsapp: WhatsApp, model: FakeModel) -> Any:
    from support_agent.api.deps import get_db_session, get_notifier
    from support_agent.channels.whatsapp import WhatsAppNotifier

    client = whatsapp.make_client(model=model)

    def _session() -> Any:
        with whatsapp.world.factory() as db:
            yield db

    client.app.dependency_overrides[get_db_session] = _session
    client.app.dependency_overrides[get_notifier] = lambda: WhatsAppNotifier(
        whatsapp.world.factory, whatsapp.sender
    )
    return client


def test_human_reply_is_delivered_to_the_customers_phone(whatsapp: WhatsApp) -> None:
    client = _client_with_notifier(whatsapp, _model())
    whatsapp.post(wa_payload(), client=client)
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    conv = _conversation_id(whatsapp)
    resp = client.post(
        f"/admin/conversations/{conv}/reply",
        json={"author": "sam", "text": "I have refunded the delivery fee."},
        headers=AUTH,
    )
    assert resp.status_code == 201
    assert whatsapp.sender.enqueued == [(f"+{WA_PHONE}", "I have refunded the delivery fee.")]
    stored = whatsapp.world.rows(
        "SELECT role, content FROM messages WHERE conversation_id = :c AND role = 'human_agent'",
        c=conv,
    )
    assert stored == [("human_agent", "I have refunded the delivery fee.")]


def test_each_customer_gets_only_their_own_reply(whatsapp: WhatsApp) -> None:
    client = _client_with_notifier(whatsapp, _model())
    other = "447700900123"
    whatsapp.post(wa_payload(phone=other), client=client)
    assert wait_for(lambda: len(whatsapp.sender.sent) == 1)
    whatsapp.post(wa_payload(), client=client)
    assert wait_for(lambda: len(whatsapp.sender.sent) == 2)
    conv = str(
        whatsapp.world.scalar(
            "SELECT c.id FROM conversations c JOIN whatsapp_contacts w ON w.user_key = c.user_key"
            " WHERE w.phone_e164 = :p",
            p=f"+{WA_PHONE}",
        )
    )
    client.post(
        f"/admin/conversations/{conv}/reply",
        json={"author": "sam", "text": "Just for you."},
        headers=AUTH,
    )
    assert whatsapp.sender.enqueued == [(f"+{WA_PHONE}", "Just for you.")]


def test_web_conversations_are_never_sent_to_whatsapp(whatsapp: WhatsApp) -> None:
    from tests.channels.conftest import new_client_id

    service = whatsapp.world.make_service(_model())
    asyncio.run(service.handle_message("web", new_client_id(), "hello"))
    conv = str(whatsapp.world.scalar("SELECT id FROM conversations WHERE channel = 'web'"))
    client = _client_with_notifier(whatsapp, _model())
    resp = client.post(
        f"/admin/conversations/{conv}/reply",
        json={"author": "sam", "text": "Hi there."},
        headers=AUTH,
    )
    assert resp.status_code == 201
    assert whatsapp.sender.enqueued == []


def test_notifier_without_a_stored_phone_sends_nothing_and_does_not_raise(
    whatsapp: WhatsApp,
) -> None:
    from support_agent.channels.whatsapp import WhatsAppNotifier

    service = whatsapp.world.make_service(_model())
    asyncio.run(service.handle_message("whatsapp", WA_PHONE, "hello"))
    conv = whatsapp.world.scalar("SELECT id FROM conversations WHERE channel = 'whatsapp'")
    notifier = WhatsAppNotifier(whatsapp.world.factory, whatsapp.sender)
    notifier.human_reply("whatsapp", conv, "text")
    assert whatsapp.sender.enqueued == []


def test_escalation_request_gets_the_fixed_hand_off_note(whatsapp: WhatsApp) -> None:
    from support_agent.conversations.service import HANDOFF_REPLY

    model = _model()
    client = whatsapp.make_client(model=model)
    whatsapp.post(wa_payload(text="I want to talk to a human agent please"), client=client)
    assert wait_for(lambda: bool(whatsapp.sender.sent))
    assert whatsapp.sender.sent == [(f"+{WA_PHONE}", HANDOFF_REPLY)]
    assert model.calls == 0
    assert whatsapp.world.scalar("SELECT count(*) FROM escalations") == 1


def test_escalated_conversation_gets_the_fixed_note_and_no_model_call(
    whatsapp: WhatsApp,
) -> None:
    from support_agent.conversations.service import ESCALATED_REPLY

    model = _model()
    client = whatsapp.make_client(model=model)
    whatsapp.post(wa_payload(text="I want a human agent"), client=client)
    assert wait_for(lambda: len(whatsapp.sender.sent) == 1)
    whatsapp.post(wa_payload(text="Hello? Anyone there?"), client=client)
    assert wait_for(lambda: len(whatsapp.sender.sent) == 2)
    assert whatsapp.sender.sent[1] == (f"+{WA_PHONE}", ESCALATED_REPLY)
    assert model.calls == 0

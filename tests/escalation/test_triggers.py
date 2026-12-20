"""detect_triggers: cheap, deterministic rules on the customer's raw text (agent-safety rule 6)."""

import pytest


@pytest.mark.parametrize(
    "text",
    [
        "I want to talk to a human",
        "Can I speak to a real person please?",
        "agent please",
        "TALK TO A HUMAN NOW",
        "get me a human agent",
    ],
)
def test_explicit_request_for_a_human(text: str) -> None:
    from support_agent.escalation import detect_triggers

    assert detect_triggers(text) == "customer_request"


@pytest.mark.parametrize(
    "text",
    [
        "I will contact my lawyer",
        "I'm going to sue you",
        "this is legal action",
        "the heater started a fire",
        "my child had an injury from this toy",
        "this product is unsafe",
    ],
)
def test_legal_and_safety_topics(text: str) -> None:
    from support_agent.escalation import detect_triggers

    assert detect_triggers(text) == "legal_safety"


@pytest.mark.parametrize(
    "text",
    [
        "This is the worst service ever, a total scam",
        "I am furious, this is a scam",
        "WORST company, I am absolutely furious!!",
    ],
)
def test_strong_negative_sentiment(text: str) -> None:
    from support_agent.escalation import detect_triggers

    assert detect_triggers(text) == "negative_sentiment"


@pytest.mark.parametrize(
    "text",
    [
        "Where is my order ORD-123456?",
        "What is your return policy?",
        "Please call me back tomorrow",
        "Can you call me when it ships?",
        "I'm a bit annoyed that it is late",
        "What is the best way to track a parcel?",
        "Do you have the red one in stock?",
        "",
    ],
)
def test_ordinary_messages_do_not_escalate(text: str) -> None:
    from support_agent.escalation import detect_triggers

    assert detect_triggers(text) is None

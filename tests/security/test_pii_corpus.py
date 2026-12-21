"""PII corpus: every format must be masked before text can reach a model (agent-safety rule 8)."""

import pytest

CASES = [
    ("write to jane.doe@example.com", "jane.doe@example.com"),
    ("write to jane+orders@example.com", "jane+orders@example.com"),
    ("write to j.o.e@mail.shop.example.co.uk", "j.o.e@mail.shop.example.co.uk"),
    ("write to UPPER.CASE@Example.COM", "UPPER.CASE@Example.COM"),
    ("write to first_last-99@sub.domain.example.org", "first_last-99@sub.domain.example.org"),
    ("call +44 20 7946 0958", "7946 0958"),
    ("call +1 (555) 123-4567", "123-4567"),
    ("call 555-123-4567", "555-123-4567"),
    ("call +49 151 23456789", "23456789"),
    ("call +923001234567", "923001234567"),
    ("call (020) 7946 0958", "7946 0958"),
    ("call +81 3-1234-5678", "1234-5678"),
    ("ship to 221B Baker Street, London NW1 6XE", "221B Baker"),
    ("ship to 742 Evergreen Terrace, Springfield", "742 Evergreen"),
    ("ship to 10 downing street, london", "10 downing"),
    ("my name is jane doe", "jane doe"),
    ("this is john smith writing", "john smith"),
    ("i am maria garcia lopez", "garcia"),
]


def test_corpus_has_enough_formats() -> None:
    assert len(CASES) >= 15


@pytest.mark.parametrize(("text", "secret"), CASES)
def test_pii_value_does_not_survive_mask(text: str, secret: str) -> None:
    from support_agent.agent.pii import PIIVault

    masked = PIIVault().mask(f"hello, {text}, thanks")
    assert secret.lower() not in masked.lower()

"""PIIVault: what the model may never see (agent-safety rule 8)."""

import pytest


def _vault() -> "PIIVault":  # type: ignore[name-defined]  # noqa: F821
    from support_agent.agent.pii import PIIVault

    return PIIVault()


def test_email_is_masked_and_restored() -> None:
    v = _vault()
    out = v.mask("write to jane.doe@example.com please")
    assert "jane.doe@example.com" not in out
    assert "[EMAIL_1]" in out
    assert v.unmask(out) == "write to jane.doe@example.com please"
    assert v.resolve("[EMAIL_1]") == "jane.doe@example.com"


@pytest.mark.parametrize(
    "phone", ["+44 20 7946 0958", "(555) 123-4567", "+1 555-123-4567", "5551234567"]
)
def test_phone_formats_are_masked(phone: str) -> None:
    v = _vault()
    out = v.mask(f"call me on {phone} tomorrow")
    assert phone not in out
    assert "[PHONE_1]" in out
    assert v.resolve("[PHONE_1]") == phone


def test_order_numbers_prices_and_quantities_are_left_alone() -> None:
    v = _vault()
    text = "Order ORD-123456 cost $1,299.00 for 3 items, SKU-00012, arriving in 5 days"
    assert v.mask(text) == text


def test_street_address_is_masked() -> None:
    v = _vault()
    out = v.mask("ship to 221B Baker Street and also 12 Main St Apt 4")
    assert "Baker" not in out
    assert "Main St" not in out
    assert "[ADDRESS_1]" in out
    assert "[ADDRESS_2]" in out


@pytest.mark.parametrize("intro", ["my name is Jane Doe", "I am Jane Doe"])
def test_introduced_name_is_masked(intro: str) -> None:
    v = _vault()
    out = v.mask(f"Hi, {intro}.")
    assert "Jane" not in out
    assert "[NAME_1]" in out


def test_registered_name_is_masked_everywhere() -> None:
    v = _vault()
    v.register_name("Jane Doe")
    out = v.mask("Please tell Jane Doe that the parcel is late")
    assert "Jane Doe" not in out
    assert v.unmask(out) == "Please tell Jane Doe that the parcel is late"


def test_same_value_gets_same_placeholder() -> None:
    v = _vault()
    out = v.mask("a@example.com then b@example.com then a@example.com")
    assert out == "[EMAIL_1] then [EMAIL_2] then [EMAIL_1]"


def test_resolve_unknown_placeholder_is_none() -> None:
    assert _vault().resolve("[EMAIL_9]") is None


def test_dict_round_trip_keeps_mapping() -> None:
    from support_agent.agent.pii import PIIVault

    v = _vault()
    masked = v.mask("mail jane@example.com or +44 20 7946 0958")
    clone = PIIVault.from_dict(v.to_dict())
    assert clone.unmask(masked) == "mail jane@example.com or +44 20 7946 0958"
    assert clone.mask("jane@example.com") == "[EMAIL_1]"


@pytest.mark.parametrize(
    "text",
    [
        "hi my name is jane doe",
        "name: jane doe",
        "you can call me jane doe",
        "Thanks, Jane Doe",
        "Regards,\nJane Doe",
        "Jane Doe here, where is my parcel?",
    ],
)
def test_names_in_common_chat_forms_are_masked(text: str) -> None:
    out = _vault().mask(text)
    assert "jane" not in out.lower()
    assert "doe" not in out.lower()
    assert "[NAME_1]" in out


def test_lowercase_name_capture_stops_before_ordinary_words() -> None:
    out = _vault().mask("my name is jane and my order is ORD-123456")
    assert "jane" not in out
    assert out.endswith("and my order is ORD-123456")


@pytest.mark.parametrize(
    ("text", "secrets"),
    [
        (
            "my address is House 12, Street 5, Gulberg III, Lahore",
            ["House 12", "Street 5", "Gulberg", "Lahore"],
        ),
        ("address: Calle Mayor 5, 28013 Madrid", ["Calle Mayor", "28013", "Madrid"]),
        ("I live at Flat 4B, 22 Baker Street, London NW1 6XE.", ["Flat 4B", "London", "NW1"]),
    ],
)
def test_introduced_address_in_any_format_is_masked(text: str, secrets: list[str]) -> None:
    v = _vault()
    out = v.mask(text)
    for secret in secrets:
        assert secret not in out
    assert "[ADDRESS_1]" in out
    assert v.unmask(out) == text


def test_introduced_address_stops_at_the_end_of_the_sentence() -> None:
    out = _vault().mask("My new address is 22 St. James Rd, Leeds. Where is ORD-123456?")
    assert "James" not in out
    assert "Leeds" not in out
    assert out.endswith(" Where is ORD-123456?")


@pytest.mark.parametrize(
    "text",
    [
        "i am happy with it",
        "this is great",
        "i am very happy",
        "this is not working",
        "i am still waiting for my parcel",
        "i'm looking for my order ORD-123456",
        "this is the second time",
        "i am super angry now",
        "Order ORD-123456 has 3 items and 2 boxes",
    ],
)
def test_ordinary_phrases_after_weak_intros_are_left_alone(text: str) -> None:
    assert _vault().mask(text) == text


@pytest.mark.parametrize(
    ("text", "secret"),
    [("this is john smith writing", "john smith"), ("i am maria garcia lopez", "garcia")],
)
def test_lowercase_names_after_weak_intros_are_masked(text: str, secret: str) -> None:
    out = _vault().mask(text)
    assert secret not in out
    assert "[NAME_1]" in out


@pytest.mark.parametrize(
    "text",
    [
        "this is order ORD-123456",
        "this is regarding ORD-654321",
        "i am about to return it",
    ],
)
def test_order_numbers_and_ordinary_phrases_are_not_masked_as_names(text: str) -> None:
    from support_agent.agent.pii import PIIVault

    assert PIIVault().mask(text) == text

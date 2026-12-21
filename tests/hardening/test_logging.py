"""Log redaction: PII and API keys never reach a log line (work-ethics: PII masked in logs)."""

import logging
from collections.abc import Iterator

import pytest

LEAKS = [
    "jane.doe+shop@mail.example.co.uk",
    "+44 20 7946 0958",
    "AIza" + "SyA1234567890abcdefghijklmnopqrstuv",  # fake key, split so secret scanners skip it
    "gsk_1234567890abcdefghijklmnop",
    "sk-proj-1234567890abcdefghijkl",
    "dGhpcy1pcy1hLWxvbmctYmFzZTY0dXJsLXRva2VuLTEyMzQ1Njc4",
]


def _record(msg: str, *args: object) -> logging.LogRecord:
    return logging.LogRecord("t", logging.INFO, __file__, 1, msg, args or None, None)


@pytest.fixture
def clean_root() -> Iterator[logging.Logger]:
    root = logging.getLogger()
    saved, level = list(root.handlers), root.level
    root.handlers.clear()
    yield root
    root.handlers[:] = saved
    root.setLevel(level)


@pytest.mark.parametrize("leak", LEAKS)
def test_filter_masks_leaks_in_the_message(leak: str) -> None:
    from support_agent.logging_setup import PIIRedactingFilter

    record = _record(f"customer wrote {leak} yesterday")
    assert PIIRedactingFilter().filter(record) is True
    assert leak not in record.getMessage()
    assert "customer wrote" in record.getMessage()


@pytest.mark.parametrize("leak", LEAKS)
def test_filter_masks_leaks_in_args(leak: str) -> None:
    from support_agent.logging_setup import PIIRedactingFilter

    record = _record("value=%s", leak)
    PIIRedactingFilter().filter(record)
    assert leak not in record.getMessage()


@pytest.mark.parametrize("leak", LEAKS)
def test_filter_masks_leaks_in_non_string_args(leak: str) -> None:
    """`logger.error("failed: %s", exc)` is common: the exception text may carry PII or a key."""
    from support_agent.logging_setup import PIIRedactingFilter

    record = _record("failed: %s (%r)", ValueError(f"bad input {leak}"), [leak])
    PIIRedactingFilter().filter(record)
    assert leak not in record.getMessage()
    assert "failed: bad input" in record.getMessage()


def test_filter_keeps_numeric_args_usable() -> None:
    from support_agent.logging_setup import PIIRedactingFilter

    record = _record("%d rows, %.1f s, ok=%s", 3, 1.25, True)
    PIIRedactingFilter().filter(record)
    assert record.getMessage() == "3 rows, 1.2 s, ok=True"


def test_filter_masks_leaks_in_stack_info() -> None:
    from support_agent.logging_setup import PIIRedactingFilter

    record = _record("boom")
    record.stack_info = f"Stack (most recent call last):\n  token {LEAKS[2]}"
    PIIRedactingFilter().filter(record)
    assert LEAKS[2] not in (record.stack_info or "")


def test_filter_keeps_harmless_text_unchanged() -> None:
    from support_agent.logging_setup import PIIRedactingFilter

    record = _record("conversation 1234 closed after idle period")
    PIIRedactingFilter().filter(record)
    assert record.getMessage() == "conversation 1234 closed after idle period"


def test_configure_logging_installs_filter_on_root_handlers(clean_root: logging.Logger) -> None:
    from support_agent.logging_setup import PIIRedactingFilter, configure_logging

    configure_logging(logging.INFO)
    configure_logging(logging.INFO)  # idempotent
    assert clean_root.handlers
    for handler in clean_root.handlers:
        assert sum(isinstance(f, PIIRedactingFilter) for f in handler.filters) == 1


def test_create_app_configures_logging(clean_root: logging.Logger) -> None:
    from support_agent.api.main import create_app
    from support_agent.logging_setup import PIIRedactingFilter

    create_app(docs_enabled=False)
    assert any(isinstance(f, PIIRedactingFilter) for h in clean_root.handlers for f in h.filters)

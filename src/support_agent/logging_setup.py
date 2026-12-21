"""Logging that cannot leak: emails, phone numbers and API keys are redacted on every handler.

`configure_logging` installs one `PIIRedactingFilter` on each root handler (and on uvicorn's own
handlers, which do not propagate to root). It is idempotent, so `create_app` can call it on every
start. Redaction is a safety net: code should still never log customer text or secrets.
"""

import logging
import re
from typing import Any

from support_agent.agent.pii import PHONE_PATTERN, is_phone

LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"
UVICORN_LOGGERS = ("uvicorn", "uvicorn.error", "uvicorn.access")

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}")
# Provider key shapes: Google (AIza...), Groq (gsk_...), OpenAI-style (sk-...), plus any long
# url-safe token (secrets.token_urlsafe, bearer tokens, webhook secrets).
_API_KEY = re.compile(r"\b(?:AIza[0-9A-Za-z_\-]{20,}|gsk_[0-9A-Za-z]{10,}|sk-[0-9A-Za-z_\-]{10,})")
_LONG_TOKEN = re.compile(r"(?<![\w\-])[A-Za-z0-9_\-]{32,}(?![\w\-])")
# Conversation and request ids stay readable: they are what you search the logs for.
_UUID = re.compile(r"[0-9a-fA-F]{8}-(?:[0-9a-fA-F]{4}-){3}[0-9a-fA-F]{12}")


def _token(match: re.Match[str]) -> str:
    return match.group(0) if _UUID.fullmatch(match.group(0)) else "[SECRET]"


def redact(text: str) -> str:
    """Replace emails, phone numbers and secret-looking tokens in one log string."""
    text = _EMAIL.sub("[EMAIL]", text)
    text = _API_KEY.sub("[SECRET]", text)
    text = _LONG_TOKEN.sub(_token, text)
    return PHONE_PATTERN.sub(lambda m: "[PHONE]" if is_phone(m.group(0)) else m.group(0), text)


def _redact_value(value: Any) -> Any:
    """Strings are redacted; numbers stay numbers (for `%d`); anything else (an exception, a
    list, a model) is turned into its redacted text, because its `str()` may carry PII."""
    if isinstance(value, str):
        return redact(value)
    if value is None or isinstance(value, int | float):
        return value
    return redact(str(value))


class PIIRedactingFilter(logging.Filter):
    """Redacts the message, its arguments and any traceback text; never drops a record.

    Arguments keep their shape (tuple or dict), because some formatters (uvicorn's access log)
    read them by position.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = redact(record.msg)
        if isinstance(record.args, tuple):
            record.args = tuple(_redact_value(a) for a in record.args)
        elif isinstance(record.args, dict):
            record.args = {k: _redact_value(v) for k, v in record.args.items()}
        if record.exc_info and not record.exc_text:
            record.exc_text = logging.Formatter().formatException(record.exc_info)
        if record.exc_text:
            record.exc_text = redact(record.exc_text)
        if record.stack_info:
            record.stack_info = redact(record.stack_info)
        return True


def _install(handler: logging.Handler) -> None:
    if not any(isinstance(f, PIIRedactingFilter) for f in handler.filters):
        handler.addFilter(PIIRedactingFilter())


def configure_logging(level: int = logging.INFO) -> None:
    """Make sure root logs somewhere and every handler we know of redacts PII. Idempotent."""
    root = logging.getLogger()
    if not root.handlers:
        stream = logging.StreamHandler()
        stream.setFormatter(logging.Formatter(LOG_FORMAT))
        root.addHandler(stream)
        root.setLevel(level)
    for handler in root.handlers:
        _install(handler)
    for name in UVICORN_LOGGERS:
        for handler in logging.getLogger(name).handlers:
            _install(handler)

"""Unit checks for the web channel's safety helpers (no database, no AI API)."""

import asyncio
import gc
import logging
from typing import Any

import pytest

from support_agent.channels.ratelimit import SlidingWindowLimiter


def test_limiter_memory_is_capped_under_a_flood_of_fresh_keys() -> None:
    """Many IPs (an IPv6 range) each sending once must not grow the table without bound."""
    limiter = SlidingWindowLimiter(5, max_keys=100, clock=lambda: 1000.0)
    for n in range(5000):
        assert limiter.hit([f"ip:{n}"]) == 0
    assert len(limiter) <= 100


def test_limiter_cap_still_limits_a_busy_key() -> None:
    now = [0.0]
    limiter = SlidingWindowLimiter(2, max_keys=50, clock=lambda: now[0])
    assert limiter.hit(["ip:busy"]) == 0
    assert limiter.hit(["ip:busy"]) == 0
    assert limiter.hit(["ip:busy"]) > 0


def test_failed_background_turn_logs_only_the_error_class(caplog: pytest.LogCaptureFixture) -> None:
    """A turn whose browser went away must not let asyncio log the exception text (may hold PII)."""
    from support_agent.channels.web import track_turn

    unretrieved: list[dict[str, Any]] = []

    async def boom() -> str:
        raise RuntimeError("customer jane@example.com secret-detail")

    async def main() -> None:
        asyncio.get_running_loop().set_exception_handler(lambda _loop, ctx: unretrieved.append(ctx))
        task = track_turn(boom())
        await asyncio.wait({task})
        await asyncio.sleep(0)
        del task
        gc.collect()

    with caplog.at_level(logging.ERROR):
        asyncio.run(main())
    assert unretrieved == []
    assert "RuntimeError" in caplog.text
    assert "jane@example.com" not in caplog.text
    assert "secret-detail" not in caplog.text

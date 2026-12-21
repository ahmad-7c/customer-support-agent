"""WaSenderAPI transport (M8): an HTTP client and a rate-limited send queue.

- `WaSenderClient.send_text` posts to `/api/send-message` with the session API key as a Bearer
  token. Replies longer than WhatsApp's 4096-character limit are split. A 429 waits the
  `retry_after` the API names and retries once. Errors never carry the key, a phone number or a
  message text: only a fixed description and the HTTP status.
- `SendQueue` serialises every send and keeps a minimum gap between them (the trial plan allows
  one message a minute), so a burst of customers cannot get the number rate-limited or banned.
  The backlog is bounded (`max_pending`): past it a send fails at once instead of piling up
  waiting tasks and memory without end.
  `enqueue` is the fire-and-forget entry for synchronous code (the human-reply notifier).
"""

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol

import httpx2

logger = logging.getLogger(__name__)

MAX_CHUNK_CHARS = 4096
MAX_RETRY_WAIT_SECONDS = 300.0
DEFAULT_RETRY_WAIT_SECONDS = 60.0
REQUEST_TIMEOUT_SECONDS = 30.0
MAX_PENDING_SENDS = 100


class WaSenderError(Exception):
    """A send failed. The message is safe to log: no key, phone number or text."""


class TextClient(Protocol):
    async def send_text(self, to: str, text: str) -> None: ...


def _chunks(text: str) -> list[str]:
    return [text[i : i + MAX_CHUNK_CHARS] for i in range(0, len(text), MAX_CHUNK_CHARS)] or [""]


def _retry_after(response: httpx2.Response) -> float:
    try:
        body = response.json()
    except ValueError:
        body = None
    value = body.get("retry_after") if isinstance(body, dict) else None
    if isinstance(value, bool) or not isinstance(value, int | float):
        value = response.headers.get("Retry-After")
    try:
        seconds = float(value) if value is not None else DEFAULT_RETRY_WAIT_SECONDS
    except ValueError:
        seconds = DEFAULT_RETRY_WAIT_SECONDS
    return min(max(seconds, 1.0), MAX_RETRY_WAIT_SECONDS)


class WaSenderClient:
    def __init__(
        self,
        api_key: str,
        base_url: str,
        *,
        http: httpx2.AsyncClient | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._api_key = api_key
        self._url = base_url.rstrip("/") + "/api/send-message"
        self._http = http or httpx2.AsyncClient(timeout=REQUEST_TIMEOUT_SECONDS)
        self._sleep = sleep

    def __repr__(self) -> str:
        return f"WaSenderClient(url={self._url!r})"

    async def send_text(self, to: str, text: str) -> None:
        for chunk in _chunks(text):
            await self._post(to, chunk)

    async def _post(self, to: str, text: str) -> None:
        for attempt in (1, 2):
            try:
                response = await self._http.post(
                    self._url,
                    json={"to": to, "text": text},
                    headers={"Authorization": f"Bearer {self._api_key}"},
                )
            except httpx2.HTTPError:
                raise WaSenderError("WaSender request failed (network error)") from None
            if response.status_code == 429:
                if attempt == 2:
                    raise WaSenderError("WaSender rate limit reached (HTTP 429)")
                await self._sleep(_retry_after(response))
                continue
            if not response.is_success:
                raise WaSenderError(f"WaSender returned HTTP {response.status_code}")
            try:
                body = response.json()
            except ValueError:
                return
            if isinstance(body, dict) and body.get("success") is False:
                raise WaSenderError("WaSender reported the message as not sent")
            return


class SendQueue:
    """One send at a time, at least `min_interval_seconds` apart, at most `max_pending` queued."""

    def __init__(
        self,
        client: TextClient,
        *,
        min_interval_seconds: float,
        max_pending: int = MAX_PENDING_SENDS,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._interval = min_interval_seconds
        self._max_pending = max_pending
        self._pending = 0
        self._clock = clock
        self._sleep = sleep
        self._lock = asyncio.Lock()
        self._last: float | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._tasks: set[asyncio.Task[None]] = set()

    def attach(self, loop: asyncio.AbstractEventLoop) -> None:
        """Remember the server's event loop, so threads can enqueue onto it."""
        self._loop = loop

    async def send(self, to: str, text: str) -> None:
        if self._pending >= self._max_pending:
            raise WaSenderError("send queue is full, message dropped")
        self._pending += 1
        try:
            async with self._lock:
                if self._last is not None:
                    wait = self._last + self._interval - self._clock()
                    if wait > 0:
                        await self._sleep(wait)
                try:
                    await self._client.send_text(to, text)
                finally:
                    self._last = self._clock()
        finally:
            self._pending -= 1

    def enqueue(self, to: str, text: str) -> None:
        """Send in the background from sync code. Failures are logged (type only), not raised."""
        try:
            running: asyncio.AbstractEventLoop | None = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        loop = running or self._loop
        if loop is None or loop.is_closed():
            raise WaSenderError("send queue has no running event loop")
        if loop is running:
            task = loop.create_task(self._deliver(to, text))
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)
        else:
            asyncio.run_coroutine_threadsafe(self._deliver(to, text), loop)

    async def _deliver(self, to: str, text: str) -> None:
        try:
            await self.send(to, text)
        except Exception as exc:
            logger.error("whatsapp queued send failed: %s", _describe(exc))


def _describe(exc: BaseException) -> Any:
    return str(exc) if isinstance(exc, WaSenderError) else type(exc).__name__

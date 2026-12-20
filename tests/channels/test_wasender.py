"""WaSenderAPI client and send queue (M8): fake HTTP transport, fake clock, no network."""

import asyncio
import json
from typing import Any

import httpx2
import pytest

API_KEY = "test-wasender-api-key-0123456789"  # noqa: S105 (fake test value)
URL = "https://www.wasenderapi.com/api/send-message"


class Transport:
    """Plays `responses` in order (repeating the last) and records every request."""

    def __init__(self, *responses: httpx2.Response | Exception) -> None:
        self.responses = list(responses) or [httpx2.Response(200, json={"success": True})]
        self.requests: list[httpx2.Request] = []

    def handler(self, request: httpx2.Request) -> httpx2.Response:
        self.requests.append(request)
        step = self.responses[min(len(self.requests) - 1, len(self.responses) - 1)]
        if isinstance(step, Exception):
            raise step
        return step

    def bodies(self) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests]


class Clock:
    def __init__(self) -> None:
        self.now = 0.0
        self.slept: list[float] = []

    def time(self) -> float:
        return self.now

    async def sleep(self, seconds: float) -> None:
        self.slept.append(seconds)
        self.now += seconds


def make_client(transport: Transport, clock: Clock, **kw: Any) -> Any:
    from support_agent.channels.wasender import WaSenderClient

    http = httpx2.AsyncClient(transport=httpx2.MockTransport(transport.handler))
    return WaSenderClient(
        API_KEY,
        kw.pop("base_url", "https://www.wasenderapi.com"),
        http=http,
        sleep=clock.sleep,
        **kw,
    )


def test_send_text_posts_bearer_key_and_json_body() -> None:
    transport, clock = Transport(), Clock()
    asyncio.run(make_client(transport, clock).send_text("+15551234567", "Hello"))
    request = transport.requests[0]
    assert request.method == "POST"
    assert str(request.url) == URL
    assert request.headers["Authorization"] == f"Bearer {API_KEY}"
    assert transport.bodies() == [{"to": "+15551234567", "text": "Hello"}]


def test_base_url_is_configurable() -> None:
    transport, clock = Transport(), Clock()
    asyncio.run(
        make_client(transport, clock, base_url="https://wa.example.test/").send_text("+1", "x")
    )
    assert str(transport.requests[0].url) == "https://wa.example.test/api/send-message"


def test_long_reply_is_split_into_chunks_of_at_most_4096() -> None:
    transport, clock = Transport(), Clock()
    text = "a" * 9000
    asyncio.run(make_client(transport, clock).send_text("+15551234567", text))
    parts = [b["text"] for b in transport.bodies()]
    assert len(parts) == 3
    assert all(0 < len(p) <= 4096 for p in parts)
    assert "".join(parts) == text
    assert {b["to"] for b in transport.bodies()} == {"+15551234567"}


def test_short_reply_is_one_request() -> None:
    transport, clock = Transport(), Clock()
    asyncio.run(make_client(transport, clock).send_text("+1555", "b" * 4096))
    assert len(transport.requests) == 1


def test_429_waits_retry_after_and_retries_once() -> None:
    limited = httpx2.Response(
        429, json={"message": "You have to wait 60 seconds", "retry_after": 60}
    )
    transport, clock = Transport(limited, httpx2.Response(200, json={"success": True})), Clock()
    asyncio.run(make_client(transport, clock).send_text("+1555", "hi"))
    assert len(transport.requests) == 2
    assert clock.slept and clock.slept[0] >= 60


def test_second_429_gives_up_with_a_safe_error() -> None:
    from support_agent.channels.wasender import WaSenderError

    limited = httpx2.Response(429, json={"message": "slow down", "retry_after": 60})
    transport, clock = Transport(limited), Clock()
    with pytest.raises(WaSenderError) as caught:
        asyncio.run(make_client(transport, clock).send_text("+1555", "hi"))
    assert len(transport.requests) == 2
    assert API_KEY not in str(caught.value)


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(401, json={"message": f"bad token {API_KEY}"}),
        httpx2.Response(500, text=f"boom {API_KEY}"),
        httpx2.ConnectError(f"cannot connect with {API_KEY}"),
    ],
    ids=["401", "500", "network"],
)
def test_other_errors_raise_wasender_error_without_the_key(
    response: httpx2.Response | Exception,
) -> None:
    from support_agent.channels.wasender import WaSenderError

    transport, clock = Transport(response), Clock()
    with pytest.raises(WaSenderError) as caught:
        asyncio.run(make_client(transport, clock).send_text("+1555", "hi"))
    assert API_KEY not in str(caught.value)
    assert API_KEY not in repr(caught.value)
    assert len(transport.requests) == 1


def test_client_repr_hides_the_key() -> None:
    assert API_KEY not in repr(make_client(Transport(), Clock()))


# --- send queue --------------------------------------------------------------------------------


class RecordingClient:
    def __init__(self, clock: Clock, fail_first: bool = False) -> None:
        self.clock = clock
        self.sent: list[tuple[float, str, str]] = []
        self.fail_first = fail_first

    async def send_text(self, to: str, text: str) -> None:
        if self.fail_first and not self.sent:
            self.sent.append((self.clock.now, to, "FAILED"))
            from support_agent.channels.wasender import WaSenderError

            raise WaSenderError("send failed")
        self.sent.append((self.clock.now, to, text))


def make_queue(client: Any, clock: Clock, interval: float = 5.0) -> Any:
    from support_agent.channels.wasender import SendQueue

    return SendQueue(client, min_interval_seconds=interval, clock=clock.time, sleep=clock.sleep)


def test_queue_enforces_a_minimum_interval_between_sends() -> None:
    clock = Clock()
    client = RecordingClient(clock)
    queue = make_queue(client, clock)

    async def run() -> None:
        for n in range(3):
            await queue.send("+1555", f"m{n}")

    asyncio.run(run())
    times = [t for t, _, _ in client.sent]
    assert [b - a for a, b in zip(times, times[1:], strict=False)] == [5.0, 5.0]


def test_queue_serialises_concurrent_sends() -> None:
    clock = Clock()
    client = RecordingClient(clock)
    queue = make_queue(client, clock)

    async def run() -> None:
        await asyncio.gather(*(queue.send("+1555", f"m{n}") for n in range(3)))

    asyncio.run(run())
    times = sorted(t for t, _, _ in client.sent)
    assert times == [0.0, 5.0, 10.0]
    assert sorted(text for _, _, text in client.sent) == ["m0", "m1", "m2"]


def test_queue_does_not_wait_when_enough_time_has_passed() -> None:
    clock = Clock()
    client = RecordingClient(clock)
    queue = make_queue(client, clock)

    async def run() -> None:
        await queue.send("+1555", "a")
        clock.now += 60
        await queue.send("+1555", "b")

    asyncio.run(run())
    assert clock.slept == []


def test_a_failed_send_does_not_block_the_next_one() -> None:
    from support_agent.channels.wasender import WaSenderError

    clock = Clock()
    client = RecordingClient(clock, fail_first=True)
    queue = make_queue(client, clock)

    async def run() -> None:
        with pytest.raises(WaSenderError):
            await queue.send("+1555", "a")
        await queue.send("+1555", "b")

    asyncio.run(run())
    assert client.sent[-1][2] == "b"


def test_queue_refuses_sends_past_its_backlog_limit() -> None:
    from support_agent.channels.wasender import SendQueue, WaSenderError

    release = asyncio.Event()
    sent: list[str] = []

    class SlowClient:
        async def send_text(self, to: str, text: str) -> None:
            await release.wait()
            sent.append(text)

    queue = SendQueue(SlowClient(), min_interval_seconds=0, max_pending=2)

    async def run() -> None:
        first = asyncio.create_task(queue.send("+1555", "a"))
        second = asyncio.create_task(queue.send("+1555", "b"))
        await asyncio.sleep(0)
        with pytest.raises(WaSenderError, match="full"):
            await queue.send("+1555", "c")
        release.set()
        await asyncio.gather(first, second)
        await queue.send("+1555", "d")

    asyncio.run(run())
    assert sent == ["a", "b", "d"]


# --- enqueue (fire and forget from sync code) ---------------------------------------------------


def test_enqueue_inside_a_running_loop_sends_in_the_background() -> None:
    clock = Clock()
    client = RecordingClient(clock)
    queue = make_queue(client, clock)

    async def run() -> None:
        queue.enqueue("+1555", "later")
        assert client.sent == []
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    asyncio.run(run())
    assert [(to, text) for _, to, text in client.sent] == [("+1555", "later")]


def test_enqueue_from_another_thread_uses_the_attached_loop() -> None:
    import threading

    clock = Clock()
    client = RecordingClient(clock)
    queue = make_queue(client, clock)

    async def run() -> None:
        queue.attach(asyncio.get_running_loop())
        worker = threading.Thread(target=queue.enqueue, args=("+1555", "from thread"))
        worker.start()
        await asyncio.to_thread(worker.join)
        for _ in range(20):
            await asyncio.sleep(0.01)
            if client.sent:
                break

    asyncio.run(run())
    assert [text for _, _, text in client.sent] == ["from thread"]


def test_enqueue_without_any_loop_raises_a_safe_error() -> None:
    from support_agent.channels.wasender import WaSenderError

    clock = Clock()
    with pytest.raises(WaSenderError):
        make_queue(RecordingClient(clock), clock).enqueue("+1555", "x")


def test_enqueue_swallows_send_failures() -> None:
    clock = Clock()
    client = RecordingClient(clock, fail_first=True)
    queue = make_queue(client, clock)

    async def run() -> None:
        queue.enqueue("+1555", "a")
        for _ in range(5):
            await asyncio.sleep(0)

    asyncio.run(run())
    assert len(client.sent) == 1

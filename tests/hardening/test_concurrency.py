"""Two processes serving the same customer must not corrupt the vault (advisory lock)."""

import asyncio
import threading
from typing import Any

import pytest

from tests.agent.fakes import FakeModel, Say
from tests.conversations.conftest import World, world  # noqa: F401

pytestmark = pytest.mark.integration


ADVISORY_LOCKS: Any = None


class SlowModel(FakeModel):
    advisory_locks_seen: list[int]

    def __init__(self, *a: Any, **k: Any) -> None:
        super().__init__(*a, **k)
        self.advisory_locks_seen = []

    """Keeps the turn open long enough for a second process to collide with it."""

    async def get_response(self, *args: Any, **kw: Any) -> Any:
        if ADVISORY_LOCKS is not None:
            self.advisory_locks_seen.append(ADVISORY_LOCKS())
        await asyncio.sleep(1.5)
        return await super().get_response(*args, **kw)


def test_concurrent_turns_for_one_user_keep_the_vault_consistent(world: World) -> None:  # noqa: F811
    emails = ["first.person@example.com", "second.person@example.org"]
    # Separate services: they share no in-process lock, like two worker processes.
    services = [world.make_service(SlowModel([Say("ok")] * 3)) for _ in emails]
    for i, svc in enumerate(services):  # warm up lazy imports so both turns really overlap
        asyncio.run(svc.handle_message("web", f"warmup-{i}", "hello"))
    world.execute("DELETE FROM conversations")
    errors: list[BaseException] = []
    barrier = threading.Barrier(2)

    def run(svc: Any, email: str) -> None:
        try:
            barrier.wait()
            asyncio.run(svc.handle_message("web", "same-user", f"my email is {email}"))
        except BaseException as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [
        threading.Thread(target=run, args=(s, e)) for s, e in zip(services, emails, strict=True)
    ]
    for t in threads:
        t.start()
    for t in threads:
        t.join(30)

    assert not errors
    assert world.scalar("SELECT count(*) FROM conversations") == 1
    placeholders = [r[0] for r in world.rows("SELECT placeholder FROM pii_vault_entries")]
    assert sorted(placeholders) == ["[EMAIL_1]", "[EMAIL_2]"]
    values = {r[0] for r in world.rows("SELECT value FROM pii_vault_entries")}
    assert values == set(emails)
    assert world.scalar("SELECT count(*) FROM messages WHERE role = 'assistant'") == 2


def test_a_postgres_advisory_lock_is_held_while_the_model_thinks(world: World) -> None:  # noqa: F811
    global ADVISORY_LOCKS
    ADVISORY_LOCKS = lambda: int(  # noqa: E731
        world.scalar("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND granted")
    )
    model = SlowModel([Say("ok")])
    asyncio.run(world.make_service(model).handle_message("web", "lock-user", "hello"))
    assert model.advisory_locks_seen == [1]
    assert ADVISORY_LOCKS() == 0  # released once the turn is done


def _small_pool_service(world: World, model: FakeModel, **kwargs: Any) -> Any:  # noqa: F811
    """A service whose database pool holds only 2 connections."""
    from sqlalchemy import create_engine

    from support_agent.agent.service import AgentService
    from support_agent.agent.support_agent import build_agent
    from support_agent.conversations.service import ConversationService
    from support_agent.db.session import make_session_factory
    from support_agent.kb.embedding import FakeEmbedder
    from support_agent.kb.rerank import PassthroughReranker
    from support_agent.kb.service import KnowledgeBase
    from tests.conversations.conftest import SECRET

    bind = world.factory.kw["bind"]
    small = create_engine(bind.url, pool_size=2, max_overflow=0, pool_timeout=3)
    factory = make_session_factory(small)
    kb = KnowledgeBase(factory, FakeEmbedder(), PassthroughReranker(), min_score=0.3)
    return ConversationService(
        factory, AgentService(build_agent(model)), kb, user_key_secret=SECRET, **kwargs
    )


def test_many_concurrent_customers_cannot_starve_the_connection_pool(world: World) -> None:  # noqa: F811
    """Each turn holds one connection for its lock while the model thinks; turns beyond the
    limit must wait their turn instead of deadlocking the pool (hold-and-wait)."""
    service = _small_pool_service(world, SlowModel([Say("ok")] * 3), max_concurrent_turns=1)

    async def three_customers() -> list[Any]:
        return await asyncio.gather(
            *(service.handle_message("web", f"pool-user-{i}", "hello") for i in range(3))
        )

    assert asyncio.run(three_customers()) == ["ok", "ok", "ok"]


def test_default_turn_limit_leaves_room_in_the_default_pool() -> None:
    from support_agent.conversations.service import DEFAULT_MAX_CONCURRENT_TURNS

    sqlalchemy_default_pool = 5 + 10  # QueuePool pool_size + max_overflow
    assert 1 <= DEFAULT_MAX_CONCURRENT_TURNS < sqlalchemy_default_pool

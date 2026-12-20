"""PostgresAgentSession follows the Agents SDK Session protocol and stores only given items."""

import asyncio
import uuid
from typing import Any

import pytest

from tests.conversations.conftest import World

pytestmark = pytest.mark.integration


def _new_conversation(world: World) -> uuid.UUID:
    cid = uuid.uuid4()
    world.execute(
        "INSERT INTO conversations (id, channel, user_key, status) VALUES (:i, 'web', :k, 'open')",
        i=cid,
        k=f"key-{cid}",
    )
    return cid


def _session(world: World, cid: uuid.UUID, max_items: int = 40) -> Any:
    from support_agent.conversations.session import PostgresAgentSession

    return PostgresAgentSession(world.factory, cid, max_items=max_items)


def _items(n: int) -> list[Any]:
    return [{"role": "user", "content": f"message {i}"} for i in range(n)]


def test_add_then_get_returns_items_in_order(world: World) -> None:
    s = _session(world, _new_conversation(world))
    asyncio.run(s.add_items(_items(3)))
    assert asyncio.run(s.get_items()) == _items(3)


def test_get_items_limit_returns_the_latest_n_in_chronological_order(world: World) -> None:
    s = _session(world, _new_conversation(world))
    asyncio.run(s.add_items(_items(5)))
    assert asyncio.run(s.get_items(limit=2)) == _items(5)[3:]


def test_max_items_caps_what_the_model_sees(world: World) -> None:
    s = _session(world, _new_conversation(world), max_items=4)
    asyncio.run(s.add_items(_items(10)))
    assert asyncio.run(s.get_items()) == _items(10)[6:]


def test_pop_item_removes_and_returns_the_newest(world: World) -> None:
    s = _session(world, _new_conversation(world))
    asyncio.run(s.add_items(_items(3)))
    assert asyncio.run(s.pop_item()) == _items(3)[2]
    assert asyncio.run(s.get_items()) == _items(3)[:2]


def test_pop_item_on_empty_session_returns_none(world: World) -> None:
    s = _session(world, _new_conversation(world))
    assert asyncio.run(s.pop_item()) is None


def test_clear_session_empties_only_this_conversation(world: World) -> None:
    a, b = _new_conversation(world), _new_conversation(world)
    sa, sb = _session(world, a), _session(world, b)
    asyncio.run(sa.add_items(_items(2)))
    asyncio.run(sb.add_items(_items(2)))
    asyncio.run(sa.clear_session())
    assert asyncio.run(sa.get_items()) == []
    assert asyncio.run(sb.get_items()) == _items(2)


def test_session_id_is_the_conversation_id(world: World) -> None:
    cid = _new_conversation(world)
    assert str(_session(world, cid).session_id) == str(cid)


def test_deleting_the_conversation_deletes_its_items(world: World) -> None:
    cid = _new_conversation(world)
    asyncio.run(_session(world, cid).add_items(_items(2)))
    world.execute("DELETE FROM conversations WHERE id = :i", i=cid)
    assert (
        world.scalar("SELECT count(*) FROM agent_session_items WHERE conversation_id = :i", i=cid)
        == 0
    )

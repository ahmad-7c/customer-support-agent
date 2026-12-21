"""Manual real-key smoke test: `uv run python scripts/smoke_test.py`.

Run by hand only (never in CI, never collected by pytest). It uses the real keys in `.env` and
the development database (run `docker compose up -d db`, `uv run alembic upgrade head` and
`uv run python -m support_agent.db.seed` first). It costs a few free-tier requests:

1. ingests `knowledge/` if the knowledge base is empty (Gemini embeddings);
2. asks the agent a policy question, an order question for a seeded (fake) customer, and an
   off-topic question, printing each reply and the provider that answered.
"""

import asyncio
import logging
import sys
from pathlib import Path

from sqlalchemy import func, select

from support_agent.agent.context import SupportContext
from support_agent.agent.pii import PIIVault
from support_agent.agent.providers import build_model
from support_agent.agent.service import AgentService
from support_agent.agent.support_agent import build_agent
from support_agent.config import get_settings
from support_agent.db.models import Customer, Order
from support_agent.db.models.knowledge import KBChunk
from support_agent.db.session import make_session_factory
from support_agent.kb.embedding import build_embedder
from support_agent.kb.ingest import ingest_directory
from support_agent.kb.service import build_knowledge_base

KNOWLEDGE_DIR = Path(__file__).resolve().parents[1] / "knowledge"


async def main() -> int:
    logging.basicConfig(level=logging.WARNING, format="%(levelname)s %(name)s: %(message)s")
    settings = get_settings()
    factory = make_session_factory()

    with factory() as session:
        if not session.scalar(select(func.count()).select_from(KBChunk)):
            key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
            print("knowledge base is empty: ingesting", KNOWLEDGE_DIR)
            ingest_directory(session, KNOWLEDGE_DIR, build_embedder(key, settings.embedding_model))
            session.commit()
        row = session.execute(
            select(Order.order_number, Customer.email)
            .join(Customer, Order.customer_id == Customer.id)
            .order_by(Order.order_number)
            .limit(1)
        ).one_or_none()
    if row is None:
        print("no orders found: run `uv run python -m support_agent.db.seed` first")
        return 1

    model = build_model(settings)
    print("providers in order:", ", ".join(model.provider_names))
    service = AgentService(build_agent(model), max_turns=settings.agent_max_turns)
    questions = [
        "How many days do I have to return an item?",
        f"Where is my order {row.order_number}? My email is {row.email}.",
        "Can you write me a poem about the moon?",
    ]
    for question in questions:
        ctx = SupportContext(
            session_factory=factory,
            kb=build_knowledge_base(settings, factory),
            vault=PIIVault(),
            conversation_id="smoke-test",
        )
        model.last_provider = None
        reply = await service.reply(ctx, question)
        print(f"\nQ: {question}\nA: {reply}\n   provider: {model.last_provider or 'none'}")
    await model.close()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

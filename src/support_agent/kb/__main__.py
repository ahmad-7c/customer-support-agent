"""Ingest the store policies: `uv run python -m support_agent.kb [--dir knowledge]`.

Embeds only policy text (never customer data) with Gemini, so GEMINI_API_KEY must be set.
"""

import argparse
import logging
from pathlib import Path

from support_agent.config import get_settings
from support_agent.db.session import make_session_factory
from support_agent.kb.embedding import build_embedder
from support_agent.kb.ingest import IngestError, ingest_directory

logger = logging.getLogger("support_agent.kb")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Ingest knowledge/*.md into the knowledge base")
    parser.add_argument("--dir", type=Path, default=Path("knowledge"))
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")

    settings = get_settings()
    key = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    try:
        embedder = build_embedder(key, settings.embedding_model)
    except RuntimeError as exc:
        raise SystemExit(f"error: {exc}") from None
    try:
        with make_session_factory()() as session, session.begin():
            report = ingest_directory(session, args.dir, embedder)
    except IngestError as exc:
        raise SystemExit(f"error: {exc}") from None
    logger.info(
        "done: %d added, %d updated, %d unchanged, %d removed, %d chunks embedded",
        report.added,
        report.updated,
        report.unchanged,
        report.removed,
        report.chunks_embedded,
    )


if __name__ == "__main__":
    main()

"""Sync `knowledge/*.md` into the knowledge base tables.

Idempotent: a file whose text and embedding model are unchanged is skipped (no embedding
call, which matters on a free tier). A changed file has its chunks replaced; a deleted file
is removed, so the agent can never cite a policy that no longer exists.
"""

import hashlib
import logging
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from support_agent.db.models.knowledge import KBChunk, KBDocument
from support_agent.kb.chunking import chunk_markdown
from support_agent.kb.embedding import Embedder

logger = logging.getLogger(__name__)

# Policies are a few KB each. The cap stops a stray export or log dump from being chunked and
# sent, at free-tier quota cost, to the embedding API.
MAX_FILE_BYTES = 200_000


class IngestError(ValueError):
    """A file in the knowledge directory is not safe to ingest; fix it and re-run."""


@dataclass(frozen=True)
class IngestReport:
    added: int = 0
    updated: int = 0
    unchanged: int = 0
    removed: int = 0
    chunks_embedded: int = 0


def _content_hash(model: str, text: str) -> str:
    return hashlib.sha256(f"{model}\n{text}".encode()).hexdigest()


def _title(text: str, source: str) -> str:
    for line in text.splitlines():
        if line.startswith("# "):
            return line[2:].strip()[:255]
    return source


def _replace_chunks(doc: KBDocument, text: str, embedder: Embedder) -> int:
    chunks = chunk_markdown(text, doc.source)
    vectors = embedder.embed_documents([f"{c.heading}\n\n{c.text}" for c in chunks])
    doc.chunks = [
        KBChunk(
            ordinal=c.ordinal,
            heading=c.heading,
            text=c.text,
            parent_text=c.parent_text,
            embedding=vector,
        )
        for c, vector in zip(chunks, vectors, strict=True)
    ]
    return len(chunks)


def _policy_files(directory: Path) -> dict[str, Path]:
    """Regular `*.md` files directly inside `directory`.

    Everything ingested is sent to the embedding API and later shown to the model, so a
    symlink (which could point at `.env` or anywhere else) or an oversized file stops the run.
    """
    root = directory.resolve()
    files: dict[str, Path] = {}
    for path in sorted(directory.glob("*.md")):
        if path.is_symlink():
            raise IngestError(f"{path.name}: symlinks are not ingested")
        if not path.is_file():
            continue
        if path.resolve().parent != root:
            raise IngestError(f"{path.name}: resolves outside the knowledge directory")
        if path.stat().st_size > MAX_FILE_BYTES:
            raise IngestError(f"{path.name}: too large (limit {MAX_FILE_BYTES} bytes)")
        files[path.name] = path
    return files


def ingest_directory(session: Session, directory: Path, embedder: Embedder) -> IngestReport:
    """Ingest every `*.md` directly in `directory`. Flushes; the caller commits.

    Raises `IngestError` before touching the database if any file is unsafe to ingest.
    """
    files = _policy_files(directory)
    existing = {d.source: d for d in session.scalars(select(KBDocument))}
    added = updated = unchanged = removed = embedded = 0

    for source, path in files.items():
        text = path.read_text(encoding="utf-8")
        digest = _content_hash(embedder.model, text)
        doc = existing.get(source)
        if doc is not None and doc.content_hash == digest:
            unchanged += 1
            continue
        if doc is None:
            doc = KBDocument(source=source)
            session.add(doc)
            added += 1
        else:
            updated += 1
        doc.title = _title(text, source)
        doc.content_hash = digest
        doc.embedding_model = embedder.model
        embedded += _replace_chunks(doc, text, embedder)
        session.flush()
        logger.info("ingested %s (%d chunks)", source, len(doc.chunks))

    for source, doc in existing.items():
        if source not in files:
            session.delete(doc)
            removed += 1
            logger.info("removed %s (file no longer exists)", source)
    session.flush()
    return IngestReport(added, updated, unchanged, removed, embedded)

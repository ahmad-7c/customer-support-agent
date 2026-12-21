"""Hybrid retrieval over knowledge-base chunks, ported from DocuMind (single brand, no org_id).

Two independent retrievers run over the same rows and their RANKS are fused:

  - **Vector leg**: pgvector cosine distance (`<=>`) on the HNSW index. Finds chunks that
    mean the same as the question but share no words with it.
  - **Keyword leg**: Postgres full-text search on the generated `tsv` column (GIN index).
    Finds the exact term (a promo code, "PayPal", "COD") an embedding smears.

Each leg fails in a way the other covers. Customer text is only ever a bound parameter.
"""

import logging
from collections.abc import Hashable, Sequence
from dataclasses import dataclass

from sqlalchemy import text
from sqlalchemy.orm import Session

from support_agent.db.models.knowledge import TS_CONFIG
from support_agent.kb.embedding import Embedder

logger = logging.getLogger(__name__)

RRF_K = 60
PER_LEG = 20
# A support question fits easily; anything longer is clipped so one huge message cannot become
# a huge embedding / rerank request (free-tier quota, latency) or an expensive tsquery.
MAX_QUERY_CHARS = 1000


def clip_query(query: str) -> str:
    return query.strip()[:MAX_QUERY_CHARS]


@dataclass(frozen=True)
class Hit:
    """One retrieved chunk with everything a citation needs.

    `score` is the fused RRF score (ordering only). `similarity` is the cosine similarity from
    the vector leg, or None if only the keyword leg found it: it is the calibrated signal the
    confidence gate thresholds, because RRF scores are rank reciprocals (about 0.016 at best).
    """

    source: str
    heading: str
    text: str
    parent_text: str
    score: float
    similarity: float | None = None

    @property
    def citation(self) -> str:
        return f"{self.source} › {self.heading}"


def rrf_fuse[T: Hashable](
    ranked_lists: Sequence[Sequence[T]], k: int = RRF_K
) -> list[tuple[T, float]]:
    """Reciprocal rank fusion: score(d) = sum over lists of 1 / (k + rank(d)).

    Rank, not score: cosine similarity and ts_rank are on unrelated scales, so any weighted
    sum needs a per-corpus fudge factor. Ties keep first-seen order, so results are stable.
    """
    scores: dict[T, float] = {}
    for ranked in ranked_lists:
        for position, item in enumerate(ranked, start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + position)
    return sorted(scores.items(), key=lambda pair: -pair[1])


_VECTOR_SQL = text(
    """
    SELECT id, 1 - (embedding <=> CAST(:query_embedding AS vector)) AS similarity
    FROM kb_chunks
    ORDER BY embedding <=> CAST(:query_embedding AS vector)
    LIMIT :per_leg
    """
)

# websearch_to_tsquery never raises on malformed user input (stray quotes, bare operators),
# unlike to_tsquery. ts_rank is not BM25, which is another reason only ranks are fused.
_TEXT_SQL = text(
    f"""
    SELECT id
    FROM kb_chunks
    WHERE tsv @@ websearch_to_tsquery('{TS_CONFIG}', :query_text)
    ORDER BY ts_rank(tsv, websearch_to_tsquery('{TS_CONFIG}', :query_text)) DESC, id
    LIMIT :per_leg
    """  # noqa: S608  (TS_CONFIG is a module constant, never user input)
)

_HYDRATE_SQL = text(
    """
    SELECT c.id, d.source, c.heading, c.text, c.parent_text
    FROM kb_chunks c JOIN kb_documents d ON d.id = c.document_id
    WHERE c.id = ANY(:ids)
    """
)


def _vector_literal(vector: Sequence[float]) -> str:
    return "[" + ",".join(repr(float(v)) for v in vector) + "]"


def search(session: Session, query: str, embedder: Embedder, k: int = 8) -> list[Hit]:
    """Top `k` chunks for `query` (clipped to MAX_QUERY_CHARS), fused from both legs, best first."""
    query = clip_query(query)
    if not query:
        return []
    per_leg = max(PER_LEG, k)
    vector_rows = session.execute(
        _VECTOR_SQL,
        {"query_embedding": _vector_literal(embedder.embed_query(query)), "per_leg": per_leg},
    ).all()
    similarity = {row[0]: float(row[1]) for row in vector_rows}
    text_ids = [
        row[0]
        for row in session.execute(_TEXT_SQL, {"query_text": query, "per_leg": per_leg}).all()
    ]
    fused = rrf_fuse([[row[0] for row in vector_rows], text_ids])[:k]
    if not fused:
        return []
    rows = {
        row[0]: row
        for row in session.execute(_HYDRATE_SQL, {"ids": [cid for cid, _ in fused]}).all()
    }
    return [
        Hit(row[1], row[2], row[3], row[4], score, similarity.get(chunk_id))
        for chunk_id, score in fused
        if (row := rows.get(chunk_id)) is not None
    ]

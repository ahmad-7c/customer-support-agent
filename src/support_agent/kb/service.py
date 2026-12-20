"""The knowledge base as the agent sees it: question in, gated and cited context out."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from support_agent.config import Settings
from support_agent.db.models.knowledge import KBDocument
from support_agent.kb.embedding import Embedder, build_embedder
from support_agent.kb.rerank import Reranker, build_reranker
from support_agent.kb.retrieval import Hit, clip_query, search

logger = logging.getLogger(__name__)

CANDIDATES = 20


@dataclass(frozen=True)
class KBResult:
    """`confident` False means: say "I don't know" and offer a human (agent-safety rule 5).

    When not confident, `hits` is empty; `top_similarity` is kept for logging and the eval.
    """

    hits: list[Hit] = field(default_factory=list)
    confident: bool = False
    top_similarity: float | None = None

    @property
    def citations(self) -> list[str]:
        """Unique `source › heading` labels, best hit first."""
        return list(dict.fromkeys(h.citation for h in self.hits))


class KnowledgeBase:
    def __init__(
        self,
        session_factory: Callable[[], Session],
        embedder: Embedder,
        reranker: Reranker,
        min_score: float,
        top_k: int = 4,
    ) -> None:
        self._session_factory = session_factory
        self._embedder = embedder
        self._reranker = reranker
        self._min_score = min_score
        self._top_k = top_k

    @property
    def min_score(self) -> float:
        return self._min_score

    def ranked_hits(self, query: str) -> list[Hit]:
        """Reranked hits with no gate applied (what the eval measures retrieval on).

        `query` must already be PII-masked (agent-safety rule 8): it goes to Gemini for
        embedding and, when a key is set, to Cohere for reranking.
        """
        query = clip_query(query)
        session = self._session_factory()
        # Close only a session we opened fresh. One that is already mid-transaction belongs to
        # the caller (a request, a test), and closing it would roll back their work.
        owned = not session.in_transaction()
        try:
            if not self._embedding_model_matches(session):
                return []
            candidates = search(session, query, self._embedder, k=CANDIDATES)
            return self._reranker.rerank(query, candidates, self._top_k)
        finally:
            if owned:
                session.close()

    def answer_context(self, query: str) -> KBResult:
        """Gate on the best vector similarity among the returned hits.

        RRF scores are rank reciprocals and carry no notion of "how relevant"; the cosine
        similarity does, and it does not depend on whether the reranker is up.
        """
        hits = self.ranked_hits(query)
        sims = [h.similarity for h in hits if h.similarity is not None]
        top = max(sims) if sims else None
        confident = top is not None and top >= self._min_score
        logger.info(
            "kb query: %d hits, top similarity %s, confident=%s",
            len(hits),
            "n/a" if top is None else f"{top:.3f}",
            confident,
        )
        # Not confident: no hits at all, so the agent has nothing to paraphrase into a guess.
        return KBResult(hits=hits if confident else [], confident=confident, top_similarity=top)

    def _embedding_model_matches(self, session: Session) -> bool:
        """Vectors from different models are not comparable: fail closed instead of noise."""
        stored = set(session.scalars(select(KBDocument.embedding_model).distinct()))
        stale = stored - {self._embedder.model}
        if stale:
            logger.error(
                "knowledge base was embedded with %s but the embedder is %s; re-run ingest",
                sorted(stale),
                self._embedder.model,
            )
            return False
        return True


def build_knowledge_base(
    settings: Settings, session_factory: Callable[[], Session]
) -> KnowledgeBase:
    """The production wiring: Gemini embeddings, Cohere rerank if a key is set."""
    gemini = settings.gemini_api_key.get_secret_value() if settings.gemini_api_key else None
    cohere = settings.cohere_api_key.get_secret_value() if settings.cohere_api_key else None
    return KnowledgeBase(
        session_factory,
        build_embedder(gemini, settings.embedding_model),
        build_reranker(cohere, settings.rerank_model),
        settings.kb_min_score,
        settings.kb_top_k,
    )

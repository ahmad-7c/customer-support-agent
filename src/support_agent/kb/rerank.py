"""Second-stage ordering of retrieved hits. Passthrough by default, Cohere optional.

A reranker only changes the ORDER. The confidence gate thresholds the vector similarity each
hit carries, so a dead or missing reranker can never make the gate answer everything
(the failure DocuMind hit when its gate used reranker scores).
"""

import logging
from collections.abc import Sequence
from typing import Final, Protocol

import httpx2

from support_agent.kb.retrieval import Hit

logger = logging.getLogger(__name__)

COHERE_RERANK_URL: Final = "https://api.cohere.com/v2/rerank"


class Reranker(Protocol):
    def rerank(self, query: str, hits: Sequence[Hit], top_n: int) -> list[Hit]: ...


class PassthroughReranker:
    """Keeps the fused order; the default, and what tests use."""

    def rerank(self, query: str, hits: Sequence[Hit], top_n: int) -> list[Hit]:
        return list(hits[:top_n])


class CohereReranker:
    """Cohere `rerank-v3.5` over REST. Any failure falls back to the fused order.

    Falling back rather than raising: a reranker outage should make answers slightly worse,
    not make the support agent stop answering.
    """

    def __init__(
        self,
        api_key: str,
        *,
        model: str = "rerank-v3.5",
        timeout: float = 10.0,
        url: str = COHERE_RERANK_URL,
        client: httpx2.Client | None = None,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._url = url
        self._client = client or httpx2.Client(timeout=timeout)

    def __repr__(self) -> str:
        return f"CohereReranker(model={self._model!r})"

    __str__ = __repr__

    def rerank(self, query: str, hits: Sequence[Hit], top_n: int) -> list[Hit]:
        if len(hits) <= 1:
            return list(hits[:top_n])
        try:
            response = self._client.post(
                self._url,
                headers={"Authorization": f"Bearer {self._api_key}"},
                json={
                    "model": self._model,
                    "query": query,
                    "documents": [f"{h.heading}\n{h.text}" for h in hits],
                    "top_n": top_n,
                },
            )
            response.raise_for_status()
            order = [int(r["index"]) for r in response.json()["results"]]
            if not order or any(not 0 <= i < len(hits) for i in order):
                raise ValueError("rerank indexes out of range")
        except (httpx2.HTTPError, KeyError, TypeError, ValueError) as exc:
            logger.warning("rerank failed (%s); keeping fused order", type(exc).__name__)
            return list(hits[:top_n])
        return [hits[i] for i in order[:top_n]]


def build_reranker(cohere_api_key: str | None, model: str) -> Reranker:
    return CohereReranker(cohere_api_key, model=model) if cohere_api_key else PassthroughReranker()

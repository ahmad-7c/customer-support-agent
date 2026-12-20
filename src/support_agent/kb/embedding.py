"""Texts -> unit vectors, behind a small provider interface.

Ported from DocuMind. Two things make this its own module:

  - Tests must never hit the network, so there is a deterministic fake with the same
    contract as the real client.
  - Retry policy is subtle: only the FAILED batch is retried, and only for errors that could
    succeed on a second attempt (429, 5xx, timeouts). A 400 is our request being wrong.

Only store policy text and customer *questions with PII already masked* are embedded; the
free tier may be read by humans (agent-safety rule 8).
"""

import hashlib
import logging
import math
import re
import time
from collections.abc import Callable, Sequence
from typing import Any, Final, Protocol

import httpx2

from support_agent.db.models.knowledge import EMBEDDING_DIM

logger = logging.getLogger(__name__)

GEMINI_BASE_URL: Final = "https://generativelanguage.googleapis.com/v1beta"
_TRANSIENT_STATUS: Final = frozenset({408, 409, 425, 429, 500, 502, 503, 504, 529})


class EmbeddingError(Exception):
    """Embedding failed and will not succeed by retrying (or retries ran out)."""


class _TransientError(EmbeddingError):
    pass


class Embedder(Protocol):
    """What the knowledge base needs from an embedding provider."""

    @property
    def model(self) -> str: ...

    @property
    def dim(self) -> int: ...

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]: ...

    def embed_query(self, text: str) -> list[float]: ...


def l2_normalize(values: Sequence[float]) -> list[float]:
    """Scale to unit length.

    gemini-embedding-001 only normalizes its full 3072-dim output; at 768 dims the docs say
    "you must manually normalize". Cosine ignores magnitude, but inner product would not.
    """
    norm = math.sqrt(sum(v * v for v in values))
    if norm == 0.0:
        raise EmbeddingError("provider returned an all-zero vector")
    return [v / norm for v in values]


# --------------------------------------------------------------------------- fake ----

_WORD_RE = re.compile(r"[a-z0-9]+")
_STOPWORDS: Final = frozenset(
    {
        *("a", "an", "and", "are", "as", "at", "be", "by", "can", "do", "does", "for", "from"),
        *("have", "how", "i", "if", "in", "is", "it", "many", "me", "my", "of", "on", "or"),
        *("our", "so", "that", "the", "this", "to", "was", "what", "when", "where", "which"),
        *("who", "will", "with", "you", "your"),
    }
)


def _stem(word: str) -> str:
    """Crude suffix stripping so 'returns', 'returned' and 'return' share a bucket."""
    for suffix in ("ing", "ed", "es", "s"):
        if len(word) > len(suffix) + 2 and word.endswith(suffix):
            return word[: -len(suffix)]
    return word


class FakeEmbedder:
    """Deterministic hashed bag-of-words vectors: no network, stable across processes.

    Unlike DocuMind's random-per-text fake, texts that share words land near each other, so
    retrieval and gate tests exercise real ranking behaviour with plausible similarities.
    """

    model = "fake-embedding"
    dim = EMBEDDING_DIM

    def _vector(self, text: str) -> list[float]:
        raw = [0.0] * self.dim
        words = [_stem(w) for w in _WORD_RE.findall(text.lower()) if w not in _STOPWORDS]
        for word in words:
            digest = hashlib.sha256(word.encode("utf-8")).digest()
            index = int.from_bytes(digest[:4], "big") % self.dim
            raw[index] += 1.0 if digest[4] % 2 == 0 else -1.0
        if not any(raw):
            raw[0] = 1.0  # no content words: a fixed unit vector rather than a zero one
        return l2_normalize(raw)

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        return [self._vector(t) for t in texts]

    def embed_query(self, text: str) -> list[float]:
        return self._vector(text)


# ------------------------------------------------------------------------- gemini ----


class GeminiEmbedder:
    """Gemini `gemini-embedding-001` over the REST `batchEmbedContents` endpoint.

    Why REST and not the OpenAI-compatible endpoint: Google's OpenAI-compat docs show
    embeddings with only `input` + `model` (no `dimensions`, no task type), and retrieval needs
    both: 768 dims to match the pgvector column, and RETRIEVAL_DOCUMENT / RETRIEVAL_QUERY so a
    short question lands near its answer. Why httpx2 and not `google-genai`: one small
    dependency already used by the test client, and a status code we can classify for retries.
    """

    def __init__(
        self,
        api_key: str,
        *,
        model: str = "gemini-embedding-001",
        dim: int = EMBEDDING_DIM,
        batch_size: int = 50,
        max_retries: int = 4,
        retry_base_seconds: float = 2.0,
        min_interval: float = 0.7,
        timeout: float = 30.0,
        base_url: str = GEMINI_BASE_URL,
        client: httpx2.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._api_key = api_key
        self._model = model
        self._dim = dim
        self._batch_size = batch_size
        self._max_retries = max_retries
        self._retry_base = retry_base_seconds
        # Client-side spacing between requests, so a re-ingest does not trip the free-tier
        # per-minute quota and then burn its time in backoff.
        self._min_interval = min_interval
        self._last_request: float | None = None
        self._url = f"{base_url.rstrip('/')}/models/{model}:batchEmbedContents"
        self._client = client or httpx2.Client(timeout=timeout)
        self._sleep = sleep

    def __repr__(self) -> str:
        # Explicit, so a logged object can never print the key.
        return f"GeminiEmbedder(model={self._model!r}, dim={self._dim})"

    __str__ = __repr__

    @property
    def model(self) -> str:
        return self._model

    @property
    def dim(self) -> int:
        return self._dim

    def embed_documents(self, texts: Sequence[str]) -> list[list[float]]:
        vectors: list[list[float]] = []
        for start in range(0, len(texts), self._batch_size):
            batch = list(texts[start : start + self._batch_size])
            vectors.extend(self._with_retries(batch, "RETRIEVAL_DOCUMENT"))
        return vectors

    def embed_query(self, text: str) -> list[float]:
        return self._with_retries([text], "RETRIEVAL_QUERY")[0]

    def _with_retries(self, batch: list[str], task: str) -> list[list[float]]:
        attempt = 0
        while True:
            try:
                return self._embed_batch(batch, task)
            except _TransientError as exc:
                if attempt >= self._max_retries:
                    raise EmbeddingError(f"gave up after {attempt + 1} attempts: {exc}") from exc
                delay = self._retry_base * (2**attempt)
                logger.warning("embedding batch failed (%s); retry in %.1fs", exc, delay)
                self._sleep(delay)
                attempt += 1

    def _throttle(self) -> None:
        now = time.monotonic()
        if self._last_request is not None and self._min_interval > 0:
            wait = self._min_interval - (now - self._last_request)
            if wait > 0:
                self._sleep(wait)
        self._last_request = time.monotonic()

    def _embed_batch(self, batch: list[str], task: str) -> list[list[float]]:
        if not batch:
            return []
        payload = {
            "requests": [
                {
                    "model": f"models/{self._model}",
                    "content": {"parts": [{"text": text}]},
                    "taskType": task,
                    "outputDimensionality": self._dim,
                }
                for text in batch
            ]
        }
        self._throttle()
        try:
            # Header auth, never `?key=`: URLs end up in proxy logs and exception messages.
            response = self._client.post(
                self._url, json=payload, headers={"x-goog-api-key": self._api_key}
            )
        except httpx2.TransportError as exc:
            raise _TransientError(f"network error: {type(exc).__name__}") from exc
        if response.status_code in _TRANSIENT_STATUS or response.status_code >= 500:
            raise _TransientError(f"gemini HTTP {response.status_code}")
        if response.status_code >= 400:
            raise EmbeddingError(f"gemini HTTP {response.status_code} (request rejected)")
        return self._parse(response.json(), expected=len(batch))

    def _parse(self, body: Any, *, expected: int) -> list[list[float]]:
        items = body.get("embeddings") if isinstance(body, dict) else None
        if not isinstance(items, list) or len(items) != expected:
            # A silent zip would pair vectors with the wrong chunks.
            raise EmbeddingError(f"gemini returned a malformed batch (expected {expected})")
        vectors: list[list[float]] = []
        for item in items:
            values = item.get("values") if isinstance(item, dict) else None
            if not isinstance(values, list) or len(values) != self._dim:
                raise EmbeddingError(f"gemini vector is not {self._dim}-dimensional")
            vectors.append(l2_normalize([float(v) for v in values]))
        return vectors


def build_embedder(api_key: str | None, model: str) -> Embedder:
    """The real embedder; fails loudly when the key is missing instead of on first use."""
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not set; it is needed to embed the knowledge base")
    return GeminiEmbedder(api_key, model=model)

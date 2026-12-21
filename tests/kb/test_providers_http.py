"""Real provider clients, driven through a fake HTTP transport: no network, no real key."""

import json
import math
from typing import Any

import httpx2
import pytest

KEY = "test-key-not-real-123"  # noqa: S105


def _gemini(handler: Any, **kw: Any) -> Any:
    from support_agent.kb.embedding import GeminiEmbedder

    client = httpx2.Client(transport=httpx2.MockTransport(handler))
    return GeminiEmbedder(KEY, client=client, sleep=lambda _s: None, min_interval=0.0, **kw)


def _vectors(n: int, dim: int = 768) -> dict[str, Any]:
    return {"embeddings": [{"values": [float(i + 1)] * dim} for i in range(n)]}


def test_gemini_sends_task_type_dimensions_and_header_auth() -> None:
    seen: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return httpx2.Response(200, json=_vectors(2))

    out = _gemini(handler).embed_documents(["a", "b"])
    body = json.loads(seen[0].content)
    assert seen[0].url.path.endswith("/models/gemini-embedding-001:batchEmbedContents")
    assert seen[0].headers["x-goog-api-key"] == KEY
    assert KEY not in str(seen[0].url)
    assert [r["taskType"] for r in body["requests"]] == ["RETRIEVAL_DOCUMENT"] * 2
    assert all(r["outputDimensionality"] == 768 for r in body["requests"])
    assert all(math.isclose(math.sqrt(sum(x * x for x in v)), 1.0) for v in out)


def test_gemini_query_uses_query_task_type() -> None:
    bodies: list[Any] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        bodies.append(json.loads(request.content))
        return httpx2.Response(200, json=_vectors(1))

    _gemini(handler).embed_query("q")
    assert bodies[0]["requests"][0]["taskType"] == "RETRIEVAL_QUERY"


def test_gemini_batches_requests() -> None:
    sizes: list[int] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        n = len(json.loads(request.content)["requests"])
        sizes.append(n)
        return httpx2.Response(200, json=_vectors(n))

    assert len(_gemini(handler, batch_size=2).embed_documents(["a", "b", "c"])) == 3
    assert sizes == [2, 1]


def test_gemini_retries_rate_limit_then_succeeds() -> None:
    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx2.Response(429, json={"error": "slow down"})
        return httpx2.Response(200, json=_vectors(1))

    assert _gemini(handler).embed_query("q")
    assert calls["n"] == 2


def test_gemini_does_not_retry_bad_request_and_hides_key() -> None:
    from support_agent.kb.embedding import EmbeddingError

    calls = {"n": 0}

    def handler(request: httpx2.Request) -> httpx2.Response:
        calls["n"] += 1
        return httpx2.Response(400, json={"error": "bad"})

    embedder = _gemini(handler)
    with pytest.raises(EmbeddingError) as info:
        embedder.embed_query("q")
    assert calls["n"] == 1
    assert KEY not in str(info.value) and KEY not in repr(embedder)


def test_gemini_rejects_wrong_dimension_or_count() -> None:
    from support_agent.kb.embedding import EmbeddingError

    with pytest.raises(EmbeddingError):
        _gemini(lambda r: httpx2.Response(200, json=_vectors(1, dim=3))).embed_query("q")
    with pytest.raises(EmbeddingError):
        _gemini(lambda r: httpx2.Response(200, json=_vectors(1))).embed_documents(["a", "b"])


def test_cohere_reranker_reorders_and_falls_back_on_error() -> None:
    from support_agent.kb.rerank import CohereReranker
    from support_agent.kb.retrieval import Hit

    hits = [Hit("a.md", "H", f"t{i}", "p", 1.0) for i in range(3)]

    def ok(request: httpx2.Request) -> httpx2.Response:
        assert request.headers["authorization"] == f"Bearer {KEY}"
        return httpx2.Response(
            200, json={"results": [{"index": 2, "relevance_score": 0.9}, {"index": 0}]}
        )

    client = httpx2.Client(transport=httpx2.MockTransport(ok))
    assert CohereReranker(KEY, client=client).rerank("q", hits, top_n=2) == [hits[2], hits[0]]

    down = httpx2.Client(transport=httpx2.MockTransport(lambda r: httpx2.Response(503)))
    assert CohereReranker(KEY, client=down).rerank("q", hits, top_n=2) == hits[:2]

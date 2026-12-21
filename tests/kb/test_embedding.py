import math


def test_fake_embedder_is_deterministic_and_normalised() -> None:
    from support_agent.kb.embedding import FakeEmbedder

    e = FakeEmbedder()
    a = e.embed_query("return an item")
    assert a == e.embed_query("return an item")
    assert len(a) == e.dim == 768
    assert math.isclose(math.sqrt(sum(x * x for x in a)), 1.0, rel_tol=1e-6)


def test_fake_embedder_similar_texts_are_closer() -> None:
    from support_agent.kb.embedding import FakeEmbedder

    e = FakeEmbedder()
    q, near, far = e.embed_documents(
        ["days to return an item", "return an item within 30 days", "warranty covers batteries"]
    )

    def dot(x: list[float], y: list[float]) -> float:
        return sum(i * j for i, j in zip(x, y, strict=True))

    assert dot(q, near) > dot(q, far)


def test_gemini_embedder_is_importable_without_network() -> None:
    from support_agent.kb.embedding import Embedder, GeminiEmbedder

    assert Embedder is not None and GeminiEmbedder is not None

from typing import Any


def test_rrf_fuse_ranks_items_in_both_lists_first() -> None:
    from support_agent.kb.retrieval import rrf_fuse

    fused = rrf_fuse([["a", "b", "c"], ["c", "b", "d"]], k=60)
    # c: 1/63 + 1/61 = 0.032266 just beats b: 2/62 = 0.032258; then a (1/61), d (1/63)
    assert [i for i, _ in fused] == ["c", "b", "a", "d"]
    scores = dict(fused)
    assert abs(scores["c"] - (1 / 63 + 1 / 61)) < 1e-12
    assert abs(scores["b"] - 2 / 62) < 1e-12
    assert abs(scores["a"] - 1 / 61) < 1e-12
    assert abs(scores["d"] - 1 / 63) < 1e-12


def test_rrf_fuse_ties_keep_first_seen_order() -> None:
    from support_agent.kb.retrieval import rrf_fuse

    assert [i for i, _ in rrf_fuse([["x", "y"], ["y", "x"]])] == ["x", "y"]


def test_rrf_fuse_empty_lists() -> None:
    from support_agent.kb.retrieval import rrf_fuse

    assert rrf_fuse([[], []], k=60) == []


def test_passthrough_reranker_keeps_order_and_truncates() -> None:
    from support_agent.kb.rerank import PassthroughReranker
    from support_agent.kb.retrieval import Hit

    hits = [Hit("a.md", "H", f"t{i}", "p", 1.0 - i / 10) for i in range(4)]
    out = PassthroughReranker().rerank("q", hits, top_n=2)
    assert out == hits[:2]


def test_hit_citation_is_source_and_heading_path() -> None:
    from support_agent.kb.retrieval import Hit

    assert Hit("returns.md", "Returns > Window", "t", "p", 0.1).citation == (
        "returns.md › Returns > Window"
    )


def _cases(pairs: list[tuple[float, bool]]) -> list[Any]:
    from support_agent.kb.eval import ScoredCase

    return [ScoredCase(f"q{i}", ok, s) for i, (s, ok) in enumerate(pairs)]


def test_select_threshold_takes_widest_gap_below_lowest_answerable() -> None:
    from support_agent.kb.eval import select_threshold

    cases = _cases([(0.80, True), (0.70, True), (0.62, True), (0.45, False), (0.40, False)])
    choice = select_threshold(cases)
    assert choice.value == round((0.45 + 0.62) / 2, 4)
    assert choice.irreducible_false_answers == []


def test_select_threshold_reports_overlap_and_no_gap() -> None:
    from support_agent.kb.eval import select_threshold

    overlap = select_threshold(_cases([(0.6, True), (0.7, False), (0.59, False)]))
    assert overlap.irreducible_false_answers == ["q1"]
    assert overlap.value is None  # 0.59 -> 0.60 is narrower than the minimum gap
    assert select_threshold(_cases([(0.3, False)])).value is None


def test_gate_metrics_counts_false_answers_and_refusals() -> None:
    from support_agent.kb.eval import gate_metrics

    m = gate_metrics(_cases([(0.9, True), (0.5, True), (0.7, False), (0.2, False)]), 0.6)
    assert (m["gate_false_answers"], m["gate_false_refusals"], m["gate_accuracy"]) == (1, 1, 0.5)

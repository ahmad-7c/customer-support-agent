"""Measure retrieval and the confidence gate against `eval/golden_set.yaml`.

Golden cases are `{question, source}`. `source` is the policy file that answers the question,
or null for a question the store's policies do NOT answer (near-misses like "do you price
match?"), where the gate should refuse.

Retrieval and the gate are scored separately, as in DocuMind: a good ranking with a bad
threshold and a bad ranking with a good threshold need different fixes.

Run with the real embedder (needs GEMINI_API_KEY and an ingested KB):
    uv run python -m support_agent.kb.eval              # metrics at the configured threshold
    uv run python -m support_agent.kb.eval --calibrate  # also suggest a threshold
"""

import argparse
import logging
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from support_agent.kb.service import KnowledgeBase

logger = logging.getLogger(__name__)

GOLDEN_SET = Path("eval/golden_set.yaml")
MIN_GAP = 0.03


@dataclass(frozen=True)
class ScoredCase:
    question: str
    should_answer: bool
    score: float  # top vector similarity, 0.0 when nothing was retrieved


@dataclass(frozen=True)
class ThresholdChoice:
    value: float | None
    reason: str
    lowest_answerable: float | None = None
    # should-refuse questions that score at or above the lowest answerable one: no threshold
    # can refuse them without also refusing a real question. Reported, never hidden.
    irreducible_false_answers: list[str] = field(default_factory=list)


def load_golden(path: Path = GOLDEN_SET) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(data, list):
        raise ValueError(f"{path} must be a YAML list of {{question, source}} items")
    return data


def score_cases(kb: KnowledgeBase, golden: Sequence[Mapping[str, Any]]) -> list[ScoredCase]:
    cases = []
    for item in golden:
        hits = kb.ranked_hits(str(item["question"]))
        sims = [h.similarity for h in hits if h.similarity is not None]
        cases.append(
            ScoredCase(str(item["question"]), item["source"] is not None, max(sims, default=0.0))
        )
    return cases


def evaluate(kb: KnowledgeBase, golden: Sequence[Mapping[str, Any]]) -> dict[str, float]:
    """hit@k and MRR over answerable questions; gate accuracy over all of them."""
    reciprocal_ranks: list[float] = []
    for item in golden:
        if item["source"] is None:
            continue
        sources = [h.source for h in kb.ranked_hits(str(item["question"]))]
        rank = sources.index(item["source"]) + 1 if item["source"] in sources else None
        reciprocal_ranks.append(1.0 / rank if rank else 0.0)
    metrics: dict[str, float] = {
        "answerable": float(len(reciprocal_ranks)),
        "hit_at_k": sum(r > 0 for r in reciprocal_ranks) / len(reciprocal_ranks)
        if reciprocal_ranks
        else 0.0,
        "mrr": sum(reciprocal_ranks) / len(reciprocal_ranks) if reciprocal_ranks else 0.0,
    }
    metrics.update(gate_metrics(score_cases(kb, golden), kb.min_score))
    return metrics


def gate_metrics(cases: Sequence[ScoredCase], threshold: float) -> dict[str, float]:
    tp = sum(c.should_answer and c.score >= threshold for c in cases)
    fn = sum(c.should_answer and c.score < threshold for c in cases)
    fp = sum(not c.should_answer and c.score >= threshold for c in cases)
    tn = sum(not c.should_answer and c.score < threshold for c in cases)
    return {
        "gate_threshold": threshold,
        "gate_accuracy": (tp + tn) / len(cases) if cases else 0.0,
        "gate_recall": tp / (tp + fn) if tp + fn else 0.0,
        "gate_false_answers": float(fp),
        "gate_false_refusals": float(fn),
    }


def select_threshold(cases: Sequence[ScoredCase], min_gap: float = MIN_GAP) -> ThresholdChoice:
    """DocuMind's rule, fixed in advance so the number is not picked by what flatters us.

    Among scores at or below the LOWEST answerable score, take the midpoint of the widest gap
    between consecutive values. This protects recall first: a real policy question refused is
    worse than nothing, but a wrong policy answer is worse still, so overlaps are reported.
    """
    answerable = sorted(c.score for c in cases if c.should_answer)
    if not answerable:
        return ThresholdChoice(None, "no answerable questions in the golden set")
    lowest = answerable[0]
    irreducible = [c.question for c in cases if not c.should_answer and c.score >= lowest]
    region = sorted({c.score for c in cases if not c.should_answer and c.score < lowest} | {lowest})
    gaps = [(high - low, low, high) for low, high in zip(region, region[1:], strict=False)]
    if not gaps or max(gaps)[0] < min_gap:
        return ThresholdChoice(
            None,
            f"no gap of at least {min_gap} below the lowest answerable score ({lowest:.4f})",
            lowest,
            irreducible,
        )
    width, low, high = max(gaps)
    return ThresholdChoice(
        round((low + high) / 2, 4),
        f"midpoint of the widest gap {low:.4f} -> {high:.4f} (width {width:.4f})",
        lowest,
        irreducible,
    )


def main(argv: list[str] | None = None) -> None:
    from support_agent.config import get_settings
    from support_agent.db.session import make_session_factory
    from support_agent.kb.service import build_knowledge_base

    parser = argparse.ArgumentParser(description="Evaluate the knowledge base")
    parser.add_argument("--golden", type=Path, default=GOLDEN_SET)
    parser.add_argument("--calibrate", action="store_true", help="suggest KB_MIN_SCORE")
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(message)s")

    golden = load_golden(args.golden)
    try:
        kb = build_knowledge_base(get_settings(), make_session_factory())
    except RuntimeError as exc:
        raise SystemExit(f"error: {exc}") from None
    for name, value in evaluate(kb, golden).items():
        logger.info("%-20s %.4f", name, value)
    if args.calibrate:
        cases = score_cases(kb, golden)
        for case in sorted(cases, key=lambda c: c.score):
            logger.info(
                "%.4f %-7s %s",
                case.score,
                "answer" if case.should_answer else "refuse",
                case.question,
            )
        choice = select_threshold(cases)
        logger.info("suggested KB_MIN_SCORE: %s (%s)", choice.value, choice.reason)
        for question in choice.irreducible_false_answers:
            logger.info("cannot refuse without losing recall: %s", question)


if __name__ == "__main__":
    main()

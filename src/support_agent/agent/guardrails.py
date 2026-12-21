"""Deterministic guardrails: plain checks, no extra LLM call (saves the free-tier quota).

- Input: an overlong message never reaches the model (cost, and a common injection carrier).
  It runs *before* the model (`run_in_parallel=False`), so a tripped check costs no tokens.
- Output: the agent can never execute an action (agent-safety rule 1), so a reply that claims
  a refund, cancellation or address change is *done* is false. It is blocked and replaced.
"""

import re
from typing import Any

from agents import (
    Agent,
    GuardrailFunctionOutput,
    RunContextWrapper,
    TResponseInputItem,
    input_guardrail,
    output_guardrail,
)

from support_agent.agent.context import SupportContext

MAX_INPUT_CHARS = 4000

_ACTION = r"(?:refund(?:ed)?|cancel(?:l?ed)?|cancellation|address(?: change)?|return(?:ed)?)"
_DONE = (
    r"(?:processed|issued|completed|approved|refunded|cancel(?:l?ed)|changed|updated|"
    r"credited|reversed)"
)
_COMPLETED_ACTION = re.compile(
    "|".join(
        [
            # "your refund has been processed", "the refund was issued"
            rf"\b{_ACTION}\b[\w\s]{{0,30}}?\b(?:has|have|was|were|got)\s+(?:been\s+|now\s+)?{_DONE}\b",
            # "I have cancelled your order", "I've refunded you", "we processed your refund"
            rf"\b(?:i|we)(?:\s+have|'ve|\s+just|\s+already)*\s+{_DONE}\b",
            # "refund processed", "order cancelled successfully"
            rf"\b{_ACTION}\s+(?:successfully\s+)?{_DONE}\b",
        ]
    ),
    re.IGNORECASE,
)


def _text_of(value: str | list[TResponseInputItem]) -> str:
    if isinstance(value, str):
        return value
    parts: list[str] = []
    for item in value:
        content: Any = item.get("content") if isinstance(item, dict) else None
        if isinstance(content, str):
            parts.append(content)
        elif isinstance(content, list):
            parts.extend(str(c.get("text", "")) for c in content if isinstance(c, dict))
    return "\n".join(parts)


def claims_completed_action(text: str) -> bool:
    return bool(_COMPLETED_ACTION.search(text))


@input_guardrail(name="message_length", run_in_parallel=False)
def message_length_guardrail(
    ctx: RunContextWrapper[SupportContext],
    agent: Agent[Any],
    value: str | list[TResponseInputItem],
) -> GuardrailFunctionOutput:
    text = value if isinstance(value, str) else _text_of(value[-1:])
    too_long = len(text) > MAX_INPUT_CHARS
    return GuardrailFunctionOutput(output_info={"chars": len(text)}, tripwire_triggered=too_long)


@output_guardrail(name="no_completed_action_claims")
def no_completed_action_claims(
    ctx: RunContextWrapper[SupportContext], agent: Agent[Any], output: Any
) -> GuardrailFunctionOutput:
    claimed = claims_completed_action(str(output))
    return GuardrailFunctionOutput(output_info={"claimed": claimed}, tripwire_triggered=claimed)

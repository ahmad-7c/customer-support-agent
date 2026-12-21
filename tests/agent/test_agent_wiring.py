"""Static facts about the agent: tracing off, least privilege tools, guardrails."""

from tests.agent.fakes import FakeModel, Say

EXPECTED_TOOLS = {
    "search_policies",
    "verify_customer",
    "get_order_status",
    "track_shipment",
    "request_refund",
    "request_cancellation",
    "request_address_change",
    "escalate_to_human",
}


def test_tracing_is_disabled_on_import() -> None:
    import agents.tracing

    import support_agent.agent  # noqa: F401

    assert agents.tracing.get_trace_provider()._disabled is True  # type: ignore[attr-defined]  # noqa: SLF001


def test_agent_has_exactly_our_eight_function_tools() -> None:
    from agents import FunctionTool

    from support_agent.agent.support_agent import build_agent

    agent = build_agent(FakeModel([Say("hi")]))
    assert {t.name for t in agent.tools} == EXPECTED_TOOLS
    assert len(agent.tools) == 8
    assert all(isinstance(t, FunctionTool) for t in agent.tools)  # no hosted tools
    assert agent.handoffs == []


def test_instructions_state_the_safety_rules() -> None:
    from support_agent.agent.support_agent import build_agent

    text = str(build_agent(FakeModel([Say("hi")])).instructions).lower()
    assert "untrusted" in text
    assert "order number" in text
    assert "human" in text
    assert "no_confident_answer" in text


def test_guardrails_are_attached() -> None:
    from support_agent.agent.support_agent import build_agent

    agent = build_agent(FakeModel([Say("hi")]))
    assert agent.output_guardrails
    assert agent.input_guardrails

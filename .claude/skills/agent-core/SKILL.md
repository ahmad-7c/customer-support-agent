---
name: agent-core
description: Build or change the support agent itself with the Claude Agent SDK — system prompt, custom tools (in-process SDK MCP server), customer verification, escalation, approval-request flow, guardrails. Use for any agent behaviour.
context: fork
agent: general-purpose
model: opus
---

Agent design is the hardest and most safety-critical work → Opus.

1. Follow `.claude/rules/agent-safety.md` exactly. Re-read it before starting.
2. Tools are Python functions decorated with `@tool` and served by `create_sdk_mcp_server`; pass only
   these via `allowed_tools`. No built-in Bash/Read/Write/Web tools for the support agent.
3. Read tools: `search_knowledge_base`, `get_order` (requires verification), `track_shipment`.
   Action tools (`request_refund`, `request_cancellation`, `request_address_change`) only create a
   **pending approval request** and tell the customer a human will review it.
4. Tool inputs validated with Pydantic; outputs return only customer-safe fields; errors are generic to
   the customer and detailed in (PII-masked) logs.
5. Model id comes from `Settings` (default `claude-sonnet-5-5`). Check the current Claude Agent SDK docs
   (claude-api skill / platform docs) before using an API you haven't verified this session.
6. Tests with a fake model/client: verification refusal, injection attempts in messages and in KB text,
   no-execute guarantee, escalation triggers.
7. Return a summary plus one **Claude SDK lesson** paragraph for the PR. Do not commit.

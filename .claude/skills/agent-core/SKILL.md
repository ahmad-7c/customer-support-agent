---
name: agent-core
description: Build or change the support agent itself with the OpenAI Agents SDK on Gemini (primary) and Groq (fallback) — instructions, function tools, PII masking, customer verification, escalation, approval-request flow, guardrails, provider fallback. Use for any agent behaviour.
context: fork
agent: general-purpose
model: opus
---

Agent design is the hardest and most safety-critical work → Opus.

1. Follow `.claude/rules/agent-safety.md` exactly. Re-read it before starting (rules 1, 3, 8, 9 especially).
2. **SDK setup** (`openai-agents`, verified against the docs 2026-12-18; re-check the docs for any API you
   haven't used this session):
   - Non-OpenAI providers through their OpenAI-compatible endpoints with
     `OpenAIChatCompletionsModel(model=..., openai_client=AsyncOpenAI(api_key=..., base_url=...))`.
     Chat Completions, not Responses (Gemini/Groq don't support Responses).
   - Gemini: `https://generativelanguage.googleapis.com/v1beta/openai/` (beta compatibility layer).
     Groq: `https://api.groq.com/openai/v1` (no `messages[].name`, `n` must be 1).
   - `set_tracing_disabled(True)`: there is no OpenAI key, and traces would contain customer text.
   - Model ids, base URLs and keys come from `Settings`, never from code.
3. **Fallback**: the SDK has no cross-provider fallback built in. Write a `FallbackModel` that implements
   the SDK's `Model` interface (`agents.models.interface`; read the installed source for the exact
   method signatures) and calls Gemini first, Groq on rate-limit / 5xx / timeout / connection error only.
   Log which provider answered. Same tools and instructions on both. Test it with fake models.
4. **Tools** are `@function_tool` functions; `Agent(tools=[...])` holds only ours.
   Read tools: `search_knowledge_base`, `get_order` (requires verification), `track_shipment`.
   Action tools (`request_refund`, `request_cancellation`, `request_address_change`) only create a
   **pending approval request** and tell the customer a human will review it.
5. **PII masking** (rule 8) wraps every model call: mask before, un-mask after, placeholders resolved
   server-side inside tools. Test: no raw email/phone/address in any captured model request.
6. Guardrails: use the SDK's input/output guardrails for prompt-injection and out-of-policy checks
   where they fit; escalation as a tool (`escalate_to_human`).
7. Tests with fake models only (no network): verification refusal, injection attempts in messages and
   KB text, no-execute guarantee, escalation triggers, fallback switching, PII never sent.
8. Return a summary plus one **Agents SDK lesson** paragraph for the PR. Do not commit.

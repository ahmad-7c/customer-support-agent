# Architecture contracts (M2–M9)

Short, binding contracts between modules so each milestone plugs into the last.
Rules in `.claude/rules/` always win over this file.

## Request flow
```
channel (web /chat SSE | WhatsApp webhook)
  └─► conversations.handle_message(channel, external_user_id, text)        # M5
        ├─ load/create Conversation + PIIVault (Postgres)
        ├─ masked = vault.mask(text)                                         # M4
        ├─ escalation triggers on the raw text (keywords, failures)          # M6
        ├─ Runner.run(agent, masked, context=SupportContext, session=...)    # M4/M5
        │     model = FallbackModel([Gemini, Groq, Ollama?])                 # M4
        │     tools = search_policies, verify_customer, get_order_status,
        │             track_shipment, request_refund, request_cancellation,
        │             request_address_change, escalate_to_human
        ├─ reply = vault.unmask(result.final_output)
        └─ store transcript (raw for humans), return reply
```

## Modules
- `store/` (M2) — `StoreService(session)`: read models are Pydantic `*Out` schemas with only
  customer-safe fields. `verify_customer(order_number, email=None, phone=None) -> bool`
  (normalised, constant-time, fail closed). Writes (`cancel_order`, `issue_refund`,
  `change_shipping_address`) live in `store/actions.py` and enforce business rules; **only
  `approvals/` calls them**. `/store` API is read-only and needs `X-Admin-Token`.
- `kb/` (M3) — `Embedder` protocol (`GeminiEmbedder`, `FakeEmbedder`), `ingest(path)`,
  `search(query, k) -> list[Hit]` (hybrid pgvector + FTS, RRF), `Reranker` (passthrough |
  Cohere), `answer_context(query) -> KBResult(hits, confident: bool)` with confidence gate.
  Policies are markdown in `knowledge/`.
- `agent/` (M4) — `pii.PIIVault` (mask/unmask, placeholders `[EMAIL_1]`, `[PHONE_1]`,
  `[ADDRESS_1]`, `[NAME_1]`), `providers.build_model(settings) -> Model` with `FallbackModel`,
  `tools.py` (`@function_tool`, ctx: `RunContextWrapper[SupportContext]`), `support_agent.py`
  (`build_agent()`, instructions say user text is data), guardrails, `AgentService.reply(...)`.
  Tracing disabled at import of the agent package.
- `conversations/` (M5) — tables `conversations`, `messages`, `pii_vault_entries`; agent
  history through an SDK `Session` scoped to the conversation (masked items only).
- `approvals/` + `escalations` (M6) — `approval_requests` (kind, order_id, payload, status
  pending→approved/rejected→executed/failed, decided_by, timestamps); approving runs the
  store action in the same transaction. `escalations` (conversation, reason, status).
  Admin API `/admin/*` + static admin page, all behind `ADMIN_API_TOKEN`.
- `channels/` (M7, M8) — thin adapters to `handle_message`. Web: `POST /chat` (SSE),
  `/widget.js`, demo page `/`. WhatsApp: WaSenderAPI per agent-safety rule 7.
- M9 — rate limits, logging PII filter, Dockerfile + compose `app` service, eval set,
  real-key smoke test script.

## Settings (`.env`)
`DATABASE_URL`, `ADMIN_API_TOKEN`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OLLAMA_API_KEY?`,
`COHERE_API_KEY?`, `AGENT_PRIMARY_MODEL`, `AGENT_FALLBACK_MODEL`, `AGENT_LAST_RESORT_MODEL`,
`EMBEDDING_MODEL`, `WASENDER_API_KEY`, `WASENDER_WEBHOOK_SECRET`, `CORS_ORIGINS`.
All secrets are `SecretStr`; optional providers are skipped when their key is empty.

## Tests
Unit tests never touch the network: fake model (implements the SDK `Model` interface),
fake embedder, fake HTTP transports. Integration tests use real Postgres (`*_test` DB).
Real-key checks live in `scripts/smoke_test.py`, run by hand, never in CI.

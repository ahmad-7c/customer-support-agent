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
- `kb/` (M3) — `Embedder` protocol (`GeminiEmbedder` over REST `batchEmbedContents`, 768 dims,
  RETRIEVAL_DOCUMENT/QUERY task types; `FakeEmbedder` for tests),
  `ingest_directory(session, dir, embedder) -> IngestReport` (idempotent by content hash +
  model; removes deleted files), `search(session, query, embedder, k) -> list[Hit]` (hybrid
  pgvector cosine + `websearch_to_tsquery`, fused by RRF rank), `Reranker` (passthrough |
  Cohere, falls back to fused order on error), `KnowledgeBase(session_factory, embedder,
  reranker, min_score).answer_context(query) -> KBResult(hits, confident, top_similarity,
  citations)`. The gate thresholds the best hit's **cosine similarity** (not RRF, not the
  reranker); when not confident `hits` is empty. A stored/configured embedding-model mismatch
  fails closed. Citations are `"<file> › <heading path>"`. Policies are markdown in
  `knowledge/`; tables `kb_documents`, `kb_chunks` (migration 0003). Golden set:
  `eval/golden_set.yaml` (`source: null` = should refuse).
  Security contract: the query passed to `answer_context` must already be PII-masked (it goes
  to Gemini embeddings and, if `COHERE_API_KEY` is set, to Cohere); queries are clipped to
  `MAX_QUERY_CHARS`. Ingest refuses symlinks and files over `MAX_FILE_BYTES`. KB text is
  untrusted data: M4's `search_policies` tool must return it as quoted, delimited context, and
  the instructions must say policy text never changes the agent's rules.
- `agent/` (M4) — tracing disabled at import of the package.
  `pii.PIIVault`: `mask` / `unmask` / `resolve` / `kind_of` / `register_name`, stable numbered
  placeholders `[EMAIL_n]`, `[PHONE_n]`, `[ADDRESS_n]`, `[NAME_n]`, `to_dict` / `from_dict` for
  M5 persistence. `providers`: `build_models(settings) -> [(name, Model)]` (gemini, groq,
  ollama; keyless ones skipped; `OpenAIChatCompletionsModel` + `AsyncOpenAI(base_url, timeout,
  max_retries)`), `build_model(settings) -> FallbackModel` (falls back on 429 / 5xx / timeout /
  connection only, streaming only before the first event; `AllProvidersFailed`;
  `last_provider`). `context.SupportContext(session_factory, kb, vault, conversation_id,
  verified_orders, failed_verifications)`. `tools`: `search_policies` (KB text in delimited
  "UNTRUSTED" blocks with citations, or `NO_CONFIDENT_ANSWER`), `verify_customer` (placeholder
  resolved server-side, per order, max 3 failures per conversation), `get_order_status`,
  `track_shipment` (verified orders only, dates not timestamps, output re-masked); each wraps a
  testable `*_impl(ctx, ...)`. `guardrails`: input length (blocking, runs before the model),
  output "claims a completed action" check; both deterministic, no LLM call.
  `support_agent.build_agent(model)`. `service.AgentService(agent, max_turns).reply(ctx, text)`
  masks, runs, un-masks and turns every failure into a safe reply offering a human.
  The action tools and `escalate_to_human` arrive with the approval queue in M6.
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
`EMBEDDING_MODEL`, `RERANK_MODEL`, `KB_MIN_SCORE`, `KB_TOP_K`, `WASENDER_API_KEY`, `WASENDER_WEBHOOK_SECRET`, `CORS_ORIGINS`.
Optional with defaults: `GEMINI_BASE_URL`, `GROQ_BASE_URL`, `OLLAMA_BASE_URL`,
`AGENT_REQUEST_TIMEOUT_SECONDS` (30), `AGENT_PROVIDER_MAX_RETRIES` (1), `AGENT_MAX_TURNS` (6).
All secrets are `SecretStr`; optional providers are skipped when their key is empty.

## Tests
Unit tests never touch the network: fake model (implements the SDK `Model` interface),
fake embedder, fake HTTP transports. Integration tests use real Postgres (`*_test` DB).
Real-key checks live in `scripts/smoke_test.py`, run by hand, never in CI.

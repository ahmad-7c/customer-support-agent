# Architecture contracts (M2–M9)

Short, binding contracts between modules so each milestone plugs into the last.
Rules in `.claude/rules/` always win over this file.

## Request flow
```
channel (web /chat SSE | WhatsApp webhook)
  └─► conversations.handle_message(channel, external_user_id, text)        # M5
        ├─ load/create Conversation + PIIVault (Postgres)
        ├─ escalated? fixed "a human has this chat" reply, no model           # M5
        ├─ escalation.detect_triggers(raw text) → escalate, no model          # M6
        ├─ masked = vault.mask(text)                                         # M4
        ├─ Runner.run(agent, masked, context=SupportContext, session=...)    # M4/M5
        │     model = FallbackModel([Gemini, Groq, Ollama?])                 # M4
        │     tools = search_policies, verify_customer, get_order_status,
        │             track_shipment, request_refund, request_cancellation,
        │             request_address_change, escalate_to_human
        ├─ reply = vault.unmask(result.final_output)
        ├─ 3rd failed verification → escalate (repeated_failure)              # M6
        └─ store transcript (raw for humans), return reply

admin page /admin/ui ─► /admin/* (X-Admin-Token)                             # M6
        ├─ approve → ApprovalService: lock request, run store action, executed|failed
        ├─ reject, list escalations, transcript
        └─ human reply (stored as human_agent → Notifier hook) · resolve → chat back to AI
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
  `support_agent.build_agent(model)`. `service.AgentService(agent, max_turns).reply(ctx, text, session=None)`
  masks, runs, un-masks and turns every failure into a safe reply offering a human.
  Action tools (M6) `request_refund(order, reason, amount_cents=None → all still refundable)`,
  `request_cancellation(order, reason)`, `request_address_change(order, [ADDRESS_n])` require a
  verified order and only INSERT a `pending` `approval_request` (duplicate pending → the same
  reference); the address placeholder is resolved server-side and the raw address never goes
  back to the model. `escalate_to_human(reason)` (unknown reason → `agent_decision`). The agent
  package never imports `store.actions`.
- `conversations/` (M5) — `ConversationService(session_factory, agent_service, kb,
  user_key_secret=, idle_hours=24, max_items=40).handle_message(channel, external_user_id, text)
  -> str` is the only entry point for channels. Customers are found by `user_key` =
  HMAC-SHA256(`USER_KEY_SECRET`, channel user id) per channel (web and WhatsApp stay separate;
  a missing or short secret raises `RuntimeError`). One active (`open`/`escalated`) conversation
  per channel + user_key (partial unique index); an `open` one idle > `idle_hours` is closed and
  a new one starts; `escalated` ones wait for staff and get a fixed "a human agent has this
  conversation" reply with no model call. Per turn the vault, `verified_orders` and
  `failed_verifications` are restored from Postgres and saved back (they only grow). Tables
  (migration 0004): `conversations`, `messages` (raw text, roles customer/assistant/human_agent,
  for staff only, never sent to a model), `pii_vault_entries` (placeholder -> value, PK
  conversation + placeholder), `agent_session_items` (SDK items as jsonb, masked only, ordered by
  an identity `seq`). `session.PostgresAgentSession(session_factory, conversation_id, max_items,
  redact)` implements the SDK `Session` protocol: `get_items()` returns the newest `max_items`
  starting at a user turn, `get_items(limit=n)` exactly the newest n; every string is re-masked
  with the vault before it is stored. Sync DB work runs via `asyncio.to_thread`; turns of one
  customer are serialised by an in-process asyncio lock plus a Postgres
  `pg_advisory_xact_lock(advisory_lock_id(channel, user_key))` held on its own connection for
  the whole turn (M9), so several workers or servers never interleave one customer's turns.
- `approvals/` + `escalation` (M6) — tables (migration 0005): `approval_requests`
  (conversation, order, kind refund/cancellation/address_change, payload jsonb,
  customer_reason, status pending→executed|failed|rejected, decided_by, decision_note, error,
  decided_at; partial unique index: one `pending` per order + kind) and `escalations`
  (conversation, reason customer_request/legal_safety/negative_sentiment/repeated_failure/
  out_of_policy/agent_decision, status open→resolved; one `open` per conversation).
  `approvals.service.ApprovalService(session_factory)`: `list(status)`, `approve(id, by)`,
  `reject(id, by, note)`. Approve locks the row (`SELECT … FOR UPDATE`) and runs the store
  action in the same transaction, so a request executes at most once; `ActionNotAllowed` rolls
  back to a savepoint and records `failed` + `error`. Decided requests raise
  `ApprovalStateError`, unknown ids `ApprovalNotFound`. Address payloads are
  "line1[, line2], city, postal code, CC"; anything shorter fails cleanly.
  `escalation.detect_triggers(text)`: deterministic rules (legal/safety > explicit human request
  > strong negative sentiment, two signals needed), run before the model; `escalate(db, id,
  reason)` is idempotent and marks the conversation `escalated`.
  `conversations.desk.HumanDesk(session_factory, notifier)`: escalations, transcript, human
  reply (`human_agent` message, then `Notifier.human_reply(channel, conversation_id, text)`;
  `NoopNotifier` by default via the `get_notifier` dependency, channels override it in M7/M8),
  resolve (closes open escalations, conversation back to `open`).
  `/admin/*` JSON routes need `X-Admin-Token`; `/admin/ui` (+ `admin.js`, `admin.css`) is
  public static content with a strict CSP (`default-src 'self'`, no inline script, no eval,
  `frame-ancestors 'none'`); the page keeps the token in `sessionStorage` only and builds the
  DOM with `textContent` (customer text is never parsed as HTML).
- `channels/` (M7, M8) — thin adapters to `handle_message`. WhatsApp (M8): WaSenderAPI per
  agent-safety rule 7.
  **Web (M7, done):** `api/wiring.get_conversation_service` is the lazy composition root
  (settings → engine, KB with Gemini embeddings + optional Cohere rerank, `build_models` →
  `FallbackModel` → agent → `ConversationService`), cached per app; missing keys log the names
  and answer 503. `POST /chat` `{client_id, message}` streams SSE `status` → one `message`
  (sent only after the agent and guardrails finished, never partial tokens) → `done`, with
  keep-alive comments; any error becomes a fixed apology. `GET /chat/history` (id in the `X-Client-Id` header, never the URL) returns
  the active conversation (customer, assistant and `human_agent` messages, `no-store`); the
  widget polls it every 5 s while open so human replies show up. `client_id` is a random
  22-64 char url-safe string made in the browser (`crypto.getRandomValues`), hashed server-side.
  Sliding-window limits (`WEB_RATE_LIMIT_PER_MINUTE`, default 20) per client id and per IP,
  state per app, `X-Forwarded-For` ignored, 429 + `Retry-After`. CORS (`CORS_ORIGINS`, JSON
  list, default none) applies to `/chat*` only, never `/admin`. `/`, `/widget.js`, `/widget.css`
  are static with a strict CSP and `nosniff`; the widget builds DOM with `textContent` only.
  **WhatsApp (M8, done):** `POST /webhooks/whatsapp` (`channels/whatsapp.py`) checks
  `X-Webhook-Signature` with `hmac.compare_digest` before reading the body (503 when no secret is
  set, 413 over 64 KB; the global M9 `BodySizeLimit` caps every body at `MAX_REQUEST_BYTES` first),
  handles only `messages-personal.received`, ignores `fromMe`, groups, blank
  text, bad phone numbers and events older than `WHATSAPP_MAX_EVENT_AGE_SECONDS`, rate-limits per
  sender, dedupes on the message id with `INSERT ... ON CONFLICT DO NOTHING` (`whatsapp_events`),
  answers `200` at once and runs the agent as a background task. The phone (digits only) is the
  channel user id; the raw number is stored only in `whatsapp_contacts` (keyed hash -> `+number`)
  so `WhatsAppNotifier` can deliver admin replies. Replies go through `channels/wasender.py`:
  `WaSenderClient` (Bearer key, 4096-char chunks, one retry on 429 using `retry_after`) behind
  `SendQueue` (one send at a time, `WHATSAPP_MIN_SEND_INTERVAL_SECONDS` apart). Built lazily in
  `api/wiring.build_wa_sender`; `deps.get_notifier` returns the WhatsApp notifier when
  `WASENDER_API_KEY` is set. Setup: [whatsapp-setup.md](whatsapp-setup.md).
- Hardening (M9) — `logging_setup.configure_logging()` (called by `create_app`, idempotent)
  puts a `PIIRedactingFilter` on every root and uvicorn handler: emails, phone numbers, API keys
  (`AIza…`, `gsk_…`, `sk-…`) and long url-safe tokens become `[EMAIL]`/`[PHONE]`/`[SECRET]`
  (UUIDs stay readable). `api/middleware.py`: `BodySizeLimit` (413 over `MAX_REQUEST_BYTES`,
  Content-Length checked first, chunked bodies buffered up to the cap and replayed) and
  `SecurityHeaders` (`nosniff`, `no-referrer`, `X-Frame-Options: DENY` unless the response's
  own CSP has `frame-ancestors`, as the storefront's does). `require_admin` locks an IP out
  (429 + `Retry-After`) after `ADMIN_MAX_FAILURES` (10) wrong tokens in `ADMIN_LOCKOUT_SECONDS`
  (300), per-app `SlidingWindowLimiter`; correct tokens and missing headers never count.
  `GET /ready` runs `SELECT 1` through `get_db_session` (503 `{"status": "unavailable"}`, no
  details); `/health` stays dependency-free. `maintenance.purge(db, now, message_days=180,
  whatsapp_event_days=7)` + CLI `python -m support_agent.maintenance`: deletes `closed`
  conversations past the window (cascade: messages, vault, agent items, decided approvals) unless
  they have a `pending` approval or `open` escalation, orphaned `whatsapp_contacts`, and old
  `whatsapp_events`. PII masker covers one-digit area codes (`+81 3-1234-5678`) and lower-case
  "i am / this is <first> <last>" (two-three words, none ordinary). Packaging: multi-stage
  `Dockerfile` (uv, non-root `app` user, `HEALTHCHECK /health`, `--no-proxy-headers`, no `.env`),
  `.dockerignore`, compose `app` service (`env_file: .env`, waits for a healthy `db`, own
  `DATABASE_URL` with host `db`, read-only FS, no capabilities, `127.0.0.1:8000`). Security
  corpora: `tests/security/` (PII formats, prompt injections). Owner checklist:
  [real-testing.md](real-testing.md).

## Settings (`.env`)
`DATABASE_URL`, `ADMIN_API_TOKEN`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `OLLAMA_API_KEY?`,
`COHERE_API_KEY?`, `AGENT_PRIMARY_MODEL`, `AGENT_FALLBACK_MODEL`, `AGENT_LAST_RESORT_MODEL`,
`EMBEDDING_MODEL`, `RERANK_MODEL`, `KB_MIN_SCORE`, `KB_TOP_K`, `USER_KEY_SECRET`, `WASENDER_API_KEY`, `WASENDER_WEBHOOK_SECRET`, `CORS_ORIGINS`.
WhatsApp optional: `WASENDER_BASE_URL`, `WHATSAPP_MIN_SEND_INTERVAL_SECONDS` (5; 60 on the trial), `WHATSAPP_MAX_EVENT_AGE_SECONDS` (300).
Optional with defaults: `GEMINI_BASE_URL`, `GROQ_BASE_URL`, `OLLAMA_BASE_URL`,
`AGENT_REQUEST_TIMEOUT_SECONDS` (30), `AGENT_PROVIDER_MAX_RETRIES` (1), `AGENT_MAX_TURNS` (6),
`CONVERSATION_IDLE_HOURS` (24), `CONVERSATION_MAX_ITEMS` (40), `MAX_REQUEST_BYTES` (1000000),
`ADMIN_MAX_FAILURES` (10), `ADMIN_LOCKOUT_SECONDS` (300), `RETENTION_MESSAGE_DAYS` (180),
`RETENTION_WHATSAPP_EVENT_DAYS` (7). Docker compose also needs `POSTGRES_USER`,
`POSTGRES_PASSWORD`, `POSTGRES_DB`. `USER_KEY_SECRET` (random, 16+
chars) is required once a channel handles messages.
All secrets are `SecretStr`; optional providers are skipped when their key is empty.

## Tests
Unit tests never touch the network: fake model (implements the SDK `Model` interface),
fake embedder, fake HTTP transports. Integration tests use real Postgres (`*_test` DB).
Real-key checks live in `scripts/smoke_test.py`, run by hand, never in CI.

## Hardening notes (M9)
- Migration 0007: `approval_requests.conversation_id` is `ON DELETE SET NULL`, so the retention
  purge never deletes the record of who approved which refund/cancellation.
- `ConversationService` caps concurrent turns per process (`max_concurrent_turns`, default 6) and
  uses `SET LOCAL lock_timeout = 120s` on the per-customer advisory lock, so a busy app fails a turn
  instead of exhausting the DB pool.
- `BodySizeLimit` has per-path caps: 64 KB for `/webhooks/whatsapp` (before any auth), 1 MB elsewhere.
- Rate limits and the admin lockout key IPv6 clients by /64.

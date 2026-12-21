# Customer Support Agent

An AI customer support agent for an e-commerce brand that runs its **own commerce platform**
(no Shopify): it answers from the store's policies, looks up orders, escalates to humans, and
**never takes an action (refund, cancel, address change) without human approval**.

**Stack:** Python · FastAPI · OpenAI Agents SDK (Gemini, Groq + optional Ollama Cloud fallback) · PostgreSQL + pgvector · Docker

> Status: under active development. See [CLAUDE.md](CLAUDE.md) for the architecture and the
> milestone list. Every feature lands through a pull request from `developing` to `main` that
> explains what was built, why, and how it is secured.

**Knowledge base:** the store's policies are markdown files in [`knowledge/`](knowledge/)
(fictional store "Harbor & Pine"). Load them with `uv run python -m support_agent.kb` and
measure retrieval with `uv run python -m support_agent.kb.eval --calibrate`
(both need `GEMINI_API_KEY`). Only policy text is embedded, never customer data.

**Real testing:** once your keys are in `.env`, follow the ordered checklist in
[docs/real-testing.md](docs/real-testing.md) (database, seed, knowledge base, calibration, smoke
test, 5 web-chat conversations, WhatsApp, logs).

**Production-like run:** `docker compose up -d --build app` (multi-stage image, non-root user,
secrets read from `.env` at run time only; `/health` = alive, `/ready` = database reachable).
Old closed conversations are purged with `uv run python -m support_agent.maintenance`.

**Setup keys:** see [docs/api-keys.md](docs/api-keys.md) for where to get each API key (Gemini, Groq,
optional Ollama Cloud and Cohere, WhatsApp via WaSenderAPI) and the `.env` variable names.

**WhatsApp:** set `WASENDER_API_KEY`, `WASENDER_WEBHOOK_SECRET` and `USER_KEY_SECRET` in `.env`, run
`uv run alembic upgrade head`, start the server and expose it with
`cloudflared tunnel --url http://localhost:8000`. Full steps in
[docs/whatsapp-setup.md](docs/whatsapp-setup.md).

**Web chat:** start the database (`docker compose up -d db`), put `GEMINI_API_KEY` (or
`GROQ_API_KEY`) and `USER_KEY_SECRET` (random, 16+ characters) in `.env`, run
`uv run uvicorn support_agent.api.main:app --reload` and open <http://127.0.0.1:8000/>. The
demo "Harbor & Pine" storefront has the chat button in the corner. To embed the widget on
another site add `<script src="https://YOUR-API/widget.js" defer></script>` and list that
site in `CORS_ORIGINS` (a JSON list, e.g. `["https://shop.example.com"]`). Limit per minute:
`WEB_RATE_LIMIT_PER_MINUTE` (default 20). Staff reply to escalated chats at `/admin/ui`; the
customer sees those replies within about 5 seconds.

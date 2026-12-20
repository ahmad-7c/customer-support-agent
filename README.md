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

**Setup keys:** see [docs/api-keys.md](docs/api-keys.md) for where to get each API key (Gemini, Groq,
optional Ollama Cloud and Cohere, WhatsApp via WaSenderAPI) and the `.env` variable names.

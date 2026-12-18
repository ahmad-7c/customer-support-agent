# Customer Support Agent

An AI customer support agent for an e-commerce brand that runs its **own commerce platform**
(no Shopify): it answers from the store's policies, looks up orders, escalates to humans, and
**never takes an action (refund, cancel, address change) without human approval**.

**Stack:** Python · FastAPI · OpenAI Agents SDK (Gemini, Groq fallback) · PostgreSQL + pgvector · Docker

> Status: under active development. See [CLAUDE.md](CLAUDE.md) for the architecture and the
> milestone list. Every feature lands through a pull request from `developing` to `main` that
> explains what was built, why, and how it is secured.

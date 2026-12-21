# Customer Support Agent — project brief

An AI support agent for an **e-commerce brand that runs its own commerce platform** (like large
brands that build everything in-house: no Shopify). Customers chat on the web widget or WhatsApp;
the agent answers from the store's policies, looks up their orders, and hands off to a human when
needed. **It never changes anything by itself**: refunds, cancellations and address changes become
requests that a human approves.

The owner is learning the **OpenAI Agents SDK** through this project: every PR teaches one SDK concept.
(Claude Code, with the skills and hooks below, is the tool that *builds* the project; the support agent
itself runs on the OpenAI Agents SDK with Gemini, falling back to Groq.)

## Rules (read these, they are binding)
- @.claude/rules/work-ethics.md — TDD, commits, quality, secrets, PII, docs
- @.claude/rules/agent-safety.md — what the support agent may and may never do

## What the agent does
| Capability | How |
|---|---|
| Answer policy questions | RAG over `knowledge/*.md` with citations; confidence gate → "I don't know" + offer a human |
| Order help | Look up order / shipment after verifying order number + email or phone |
| Actions | `request_refund` / `request_cancellation` / `request_address_change` → **pending approval** only |
| Escalation | on request, repeated failure, angry customer, legal/safety, out-of-policy (deterministic rules before the model, plus the `escalate_to_human` tool) · admin page `/admin/ui` for approvals, escalations and human replies |
| Memory | conversations persisted in Postgres per channel user |
| Channels | web chat widget (SSE) · WhatsApp via WaSenderAPI (owner's choice; unofficial, see agent-safety rule 7) |

## Architecture
```
 web widget / WhatsApp ──► channels/ ──► agent/ (OpenAI Agents SDK, own tools only)
                                           │  PII masked ⇄ Gemini (primary) / Groq (fallback)
                                           │  read tools          │ action tools
                                           ▼                      ▼
                                   kb/ (DocuMind RAG)     approvals/ (pending) ──► human ──► store/ executes
                                   store/ (read)          conversations/ (memory)
                                           └──── PostgreSQL 17 + pgvector ────┘
```
- `src/support_agent/api/` FastAPI app and routes · `store/` custom commerce domain ·
  `kb/` retrieval ported from DocuMind · `agent/` OpenAI Agents SDK agent, tools, PII masking, provider fallback ·
  `approvals/` human approval queue · `conversations/` memory · `channels/` web + WhatsApp
- Config via `pydantic-settings` from `.env`. Model ids live in config, not in code.

## AI models
| Purpose | Model | Key | Milestone |
|---|---|---|---|
| Support agent (reasoning + tools) | Gemini Flash (`gemini-3.8-flash`, `AGENT_PRIMARY_MODEL`) via OpenAI Agents SDK (free tier) | `GEMINI_API_KEY` | M4 |
| Agent fallback (rate limit / 5xx / timeout) | Groq `llama-3.3-70b-versatile` (free tier) | `GROQ_API_KEY` | M4 |
| Last-resort fallback (optional, off without a key) | Ollama Cloud `gpt-oss:120b` via `https://ollama.com/v1` (small free quota) | `OLLAMA_API_KEY` | M4 |
| KB embeddings | Gemini `gemini-embedding-001` (free tier) | `GEMINI_API_KEY` | M3 |
| Rerank (optional) | Cohere `rerank-v3.5` (free trial) or passthrough | `COHERE_API_KEY` | M3 |
| Eval judge | Gemini Flash-Lite (free tier), PII masked first | `GEMINI_API_KEY` | M9 |

**Free-tier privacy:** Gemini's free tier may be read by human reviewers and used by Google, and its terms
say not to send personal information. So the model never sees raw customer PII (agent-safety rule 8).
Groq keeps no inference data by default (abuse logs up to 30 days). Ollama Cloud states zero data retention
and no training. Tracing to OpenAI is disabled.

## Commands
```bash
uv sync                                   # install (venv: see .claude/settings.local.json)
docker compose up -d db                   # Postgres + pgvector on 127.0.0.1:5432
uv run alembic upgrade head               # create/upgrade tables (reads DATABASE_URL via Settings)
uv run python -m support_agent.db.seed    # fake, deterministic, idempotent demo data
uv run pytest                             # all tests (integration needs the db and DATABASE_URL,
                                          # e.g. postgresql+psycopg://user:pw@localhost:5432/support_agent_test)
uv run pytest -m "not integration"        # unit tests only
uv run ruff check . && uv run ruff format --check . && uv run mypy
uv run uvicorn support_agent.api.main:app --reload
uv run python scripts/smoke_test.py          # by hand only: real keys from .env, 3 questions
uv run python -m support_agent.kb          # ingest knowledge/*.md (needs GEMINI_API_KEY)
uv run python -m support_agent.kb.eval --calibrate   # golden-set eval + suggested KB_MIN_SCORE
uv run pre-commit install                 # once per clone: git-level secret / .env guard
uv run python -m support_agent.maintenance   # retention purge (daily in production)
docker compose up -d --build app          # production-like container on 127.0.0.1:8000
```
Real-key testing checklist: [docs/real-testing.md](docs/real-testing.md).

## Workflow (enforced by hooks in `.claude/settings.json`)
1. Work only on branch `developing`. Never push to `main`, never merge PRs (the owner does).
2. Per milestone: `test-first` skill → implement with the matching skill → `security-audit` skill
   (agent/API/data milestones) → `pr-writer` skill writes `.claude/pr/PR_BODY.md` → `git commit`.
3. `pre_commit_guard.py` blocks the commit unless: on `developing`, no `.env`/secrets staged, PR body
   complete, ruff + mypy + unit tests green.
4. `post_commit_pr.py` pushes to **ahmad-7c/customer-support-agent only** and opens the PR to `main` (or comments on the open one). The guard blocks commits if `origin` points to any other repo.

## Skills → model (each runs in its own subagent)
| Skill | Model | Use for |
|---|---|---|
| `dev-env-setup` | sonnet | deps, docker, CI, tooling |
| `test-first` | sonnet | failing tests before code |
| `db-schema` | sonnet | models, migrations, seed data |
| `store-backend` | sonnet | commerce services + routes |
| `knowledge-base` | opus | RAG port from DocuMind, eval, gate calibration |
| `agent-core` | opus | OpenAI Agents SDK agent, tools, PII masking, fallback, guardrails |
| `channel-integration` | sonnet | web chat, WhatsApp (WaSenderAPI) |
| `security-audit` | opus | adversarial review before commit |
| `pr-writer` | haiku | plain-language PR description |

## Milestones
- [x] **M0** Repo, environment, rules, hooks, skills, CI
- [x] **M1** Database: commerce schema (customers, products, inventory, orders, items, shipments, returns, refunds), Alembic, seed data
- [x] **M2** Store backend: service layer + `/store` API
- [x] **M3** Knowledge base: port DocuMind retrieval core, store policies, golden-set eval
- [x] **M4** Agent core: OpenAI Agents SDK agent on Gemini with Groq (then optional Ollama Cloud) fallback, PII masking, read tools, customer verification, guardrails
- [x] **M5** Conversation memory
- [x] **M6** Escalation + human approval queue + admin page
- [x] **M7** Web chat: streaming API + widget
- [x] **M8** WhatsApp channel via WaSenderAPI: `messages-personal.received` webhook (shared secret, dedupe, ignore `fromMe`/groups), replies via `/api/send-message` with a rate-limited send queue
- [x] **M9** Hardening: rate limits, injection/PII tests, eval set, production config

**Next:** add your keys and follow [docs/real-testing.md](docs/real-testing.md).

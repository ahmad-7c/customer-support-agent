# API keys: where to get them and when they are needed

All keys go **only** in your local `.env` (git-ignored). Never paste them in code, issues or chat.

| Variable | Where to get it | Free? | Needed from |
|---|---|---|---|
| `GEMINI_API_KEY` | <https://aistudio.google.com/apikey> → "Create API key" | Free tier (Google may use free-tier data, so we mask PII) | M3 (embeddings), M4 (agent) |
| `GROQ_API_KEY` | <https://console.groq.com/keys> → "Create API Key" | Free tier, no card | M4 (fallback model) |
| `OLLAMA_API_KEY` *(optional)* | <https://ollama.com/settings/keys> (sign in) | Small free quota | M4 (last-resort fallback) |
| `COHERE_API_KEY` *(optional)* | <https://dashboard.cohere.com/api-keys> | Trial key | M3 (reranking; skipped without it) |
| `WASENDER_API_KEY`, `WASENDER_WEBHOOK_SECRET` | WaSenderAPI dashboard, see below | 3-day trial, then $6/month | M8 |

## WhatsApp via WaSenderAPI (M8)

WaSenderAPI links a normal WhatsApp number by QR code (like WhatsApp Web). No Meta business
verification, but it is **unofficial**: WhatsApp can ban the number if it gets spam reports.

1. Use a **dedicated number** for the store (spare SIM + WhatsApp Business app), never your personal one.
2. Sign up at <https://wasenderapi.com> (3-day free trial, then Basic $6/month for 1 number).
   Tip: start the trial only when M8 is ready, the trial allows just 1 message/minute and 50/day.
3. Dashboard → create a **session** → scan the QR code with the store phone.
4. Copy the session **API key** (Bearer token) → `WASENDER_API_KEY`.
5. In the session settings **generate a Webhook Secret** → `WASENDER_WEBHOOK_SECRET` (required: our
   server rejects every webhook without it).
6. Webhook URL: `https://<your-tunnel>/webhooks/whatsapp` (see [whatsapp-setup.md](whatsapp-setup.md)); subscribe **only** to
   `messages-personal.received` (one-to-one chats; no groups, no own messages).
7. If a key ever leaks: regenerate it in the dashboard and update `.env`.

Privacy: WaSenderAPI sees message content (its privacy policy says it collects it). That is the
trade-off for skipping Meta; the AI models still never see raw PII (agent-safety rule 8).

## `.env` variable names

```
DATABASE_URL=postgresql+psycopg://support:<password>@localhost:5432/support_agent
GEMINI_API_KEY=
GROQ_API_KEY=
OLLAMA_API_KEY=
COHERE_API_KEY=
OPENAI_AGENTS_DISABLE_TRACING=1
WASENDER_API_KEY=
WASENDER_WEBHOOK_SECRET=
```

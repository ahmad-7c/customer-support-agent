# API keys: where to get them and when they are needed

All keys go **only** in your local `.env` (git-ignored). Never paste them in code, issues or chat.

| Variable | Where to get it | Free? | Needed from |
|---|---|---|---|
| `GEMINI_API_KEY` | <https://aistudio.google.com/apikey> → "Create API key" | Free tier (Google may use free-tier data, so we mask PII) | M3 (embeddings), M4 (agent) |
| `GROQ_API_KEY` | <https://console.groq.com/keys> → "Create API Key" | Free tier, no card | M4 (fallback model) |
| `OLLAMA_API_KEY` *(optional)* | <https://ollama.com/settings/keys> (sign in) | Small free quota | M4 (last-resort fallback) |
| `COHERE_API_KEY` *(optional)* | <https://dashboard.cohere.com/api-keys> | Trial key | M3 (reranking; skipped without it) |
| `WHATSAPP_*` | Meta for Developers, see below | Free test number | M8 |

## WhatsApp Cloud API (M8)

1. Create a Meta developer account at <https://developers.facebook.com> and verify it.
2. **My Apps → Create app → Business** type. Add the **WhatsApp** product.
3. Meta gives you a **free test phone number** and a WhatsApp Business Account.
   On *WhatsApp → API Setup* copy:
   - **Phone number ID** → `WHATSAPP_PHONE_NUMBER_ID`
   - **Temporary access token** (expires in 24 h) → `WHATSAPP_ACCESS_TOKEN`
4. Add up to 5 of your own phone numbers as allowed recipients (test mode only talks to them).
5. **App settings → Basic → App secret** → `WHATSAPP_APP_SECRET` (we use it to check the
   `X-Hub-Signature-256` signature on every webhook, so fake requests are rejected).
6. Invent a random string for `WHATSAPP_VERIFY_TOKEN` (Meta sends it back once when you register the webhook).
7. For a token that does not expire: Meta Business Settings → **System users** → generate a token
   with `whatsapp_business_messaging` permission.
8. The webhook needs a public HTTPS URL; locally we will use a tunnel (e.g. `cloudflared`) in M8.

**Cost:** the test number is free. Customer-initiated replies (service messages) are free up to Meta's
monthly allowance (Meta announced 1,000 free service messages per number per month from
October 2026); template (business-initiated) messages are paid. Check Meta's pricing page before going live:
<https://developers.facebook.com/docs/whatsapp/pricing>.

## `.env` variable names

```
DATABASE_URL=postgresql+psycopg://support:<password>@localhost:5432/support_agent
GEMINI_API_KEY=
GROQ_API_KEY=
OLLAMA_API_KEY=
COHERE_API_KEY=
OPENAI_AGENTS_DISABLE_TRACING=1
WHATSAPP_ACCESS_TOKEN=
WHATSAPP_PHONE_NUMBER_ID=
WHATSAPP_APP_SECRET=
WHATSAPP_VERIFY_TOKEN=
```

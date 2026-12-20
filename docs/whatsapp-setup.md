# WhatsApp setup (WaSenderAPI)

How a customer message reaches the agent and back:

```
customer phone -> WaSenderAPI -> POST https://<tunnel>/webhooks/whatsapp -> agent
customer phone <- WaSenderAPI <- POST /api/send-message (our rate-limited queue) <- reply
```

WaSenderAPI links a normal WhatsApp number by QR code. It is **unofficial**: WhatsApp can ban a
number that gets spam reports, so never cold-message people and never use your personal number.

## 1. Number and session
1. Use a **dedicated number** (spare SIM + WhatsApp Business app).
2. Sign up at <https://wasenderapi.com> and create a **session**; scan the QR code with that phone.
3. Copy the session **API key** into `.env` as `WASENDER_API_KEY`.
4. In the session settings generate a **Webhook Secret** and put it in `.env` as
   `WASENDER_WEBHOOK_SECRET`. Without it, or with one shorter than 16 characters, the server
   answers 503 to every webhook (it never runs open). WaSender sends this secret as-is in the
   `X-Webhook-Signature` header (it does not sign the body), so treat it like a password: if it
   ever leaks, generate a new one in the dashboard and update `.env`.

## 2. Other `.env` values
```
USER_KEY_SECRET=<random, 16+ characters>   # phone numbers are stored as keyed hashes
WHATSAPP_MIN_SEND_INTERVAL_SECONDS=60      # trial plan: 1 message a minute
```
After the trial (paid plan) the default of 5 seconds is fine. Optional:
`WHATSAPP_MAX_EVENT_AGE_SECONDS` (default 300), `WASENDER_BASE_URL`.

## 3. Database and server
```bash
docker compose up -d db
uv run alembic upgrade head      # creates whatsapp_events and whatsapp_contacts (migration 0006)
uv run uvicorn support_agent.api.main:app
```

## 4. Public URL with a tunnel
WaSenderAPI must reach your laptop over HTTPS:
```bash
cloudflared tunnel --url http://localhost:8000
```
It prints `https://<something>.trycloudflare.com`. In the WaSender session set the webhook URL to
`https://<something>.trycloudflare.com/webhooks/whatsapp` and subscribe **only** to
`messages-personal.received` (one-to-one chats; no groups, no own messages). The URL changes every
time you restart the tunnel.

## 5. Try it
Send a WhatsApp message to the store number from another phone. The server answers the webhook
with `200` at once and replies in the background. With a 60 second send interval, replies to
several customers queue up one minute apart. Human agent replies written in `/admin/ui` on a
WhatsApp conversation are sent to the customer's phone the same way.

## What the server enforces
- Wrong or missing `X-Webhook-Signature` -> 401 (constant-time compare), before the body is read.
- Only `messages-personal.received`; own messages, groups, broadcasts/status, channels, a chat
  id whose number differs from the sender's, blank text, bad phone numbers, events older than
  5 minutes or dated in the future are acknowledged and ignored. Replies only ever go to the
  number that wrote; the bot never starts a chat (no cold messages, which also keeps the number
  safe from spam bans).
- A repeated message id is processed once (stored in Postgres).
- Bodies over 64 KB -> 413. Per-sender rate limit (`WEB_RATE_LIMIT_PER_MINUTE`). At most 100
  replies wait in the send queue; past that new replies are dropped (and logged) instead of
  piling up.
- Phone numbers, message text and keys are never logged. The raw number lives only in
  `whatsapp_contacts`, to route human replies; the model sees masked text only.

---
name: channel-integration
description: Connect customers to the agent — streaming chat API, embeddable web chat widget, WhatsApp Cloud API webhook. Use for any channel or UI work.
context: fork
agent: general-purpose
model: sonnet
---

Integration plumbing → Sonnet.

1. One channel-agnostic entry point: `handle_message(channel, external_user_id, text)`; channels are thin
   adapters around it.
2. Web chat: `POST /chat` streaming over SSE; widget is a small static JS/CSS bundle served by FastAPI.
   Escape all rendered text (no `innerHTML` with model output). CORS allow-list from `Settings`.
3. WhatsApp: `GET /webhooks/whatsapp` verify-token handshake; `POST` accepted only with a valid
   `X-Hub-Signature-256` (HMAC-SHA256 with the app secret, constant-time compare). Respond 200 fast;
   process the message asynchronously. Idempotent on message id.
4. Rate limit per sender. Never log full phone numbers.
5. Tests first: bad signature → 401, replayed message id → processed once, widget escapes HTML.
   Do not commit.

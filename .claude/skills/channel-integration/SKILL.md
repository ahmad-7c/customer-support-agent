---
name: channel-integration
description: Connect customers to the agent — streaming chat API, embeddable web chat widget, WhatsApp via WaSenderAPI webhook. Use for any channel or UI work.
context: fork
agent: general-purpose
model: sonnet
---

Integration plumbing → Sonnet.

1. One channel-agnostic entry point: `handle_message(channel, external_user_id, text)`; channels are thin
   adapters around it.
2. Web chat: `POST /chat` streaming over SSE; widget is a small static JS/CSS bundle served by FastAPI.
   Escape all rendered text (no `innerHTML` with model output). CORS allow-list from `Settings`.
3. WhatsApp (WaSenderAPI, follow agent-safety rule 7): `POST /webhooks/whatsapp` checks
   `X-Webhook-Signature` == `WASENDER_WEBHOOK_SECRET` with `hmac.compare_digest`; handle only
   `messages-personal.received`, read `data.messages.key.id`, `.key.fromMe`, `.key.cleanedSenderPn`,
   `data.messages.messageBody`; skip `fromMe`/groups; dedupe on message id; drop events > 5 min old.
   Respond 200 fast; process asynchronously. Replies: `POST https://www.wasenderapi.com/api/send-message`
   with `Authorization: Bearer WASENDER_API_KEY`, body `{"to", "text"}`, through a send queue that
   respects the plan rate limit (trial: 1/min; honour `retry_after`). Fake HTTP client in tests.
4. Rate limit per sender. Never log full phone numbers.
5. Tests first: bad/missing secret → 401, replayed message id → processed once, `fromMe` ignored,
   group ignored, stale event dropped, widget escapes HTML.
   Do not commit.

# Support-agent safety rules (apply to all agent, tool and channel code)

1. **No action without human approval.** Tools that change anything (refund, cancel, address change,
   discount) only create an `approval_request` with status `pending`. Only the approvals service,
   triggered by a human in the admin UI, executes it. The agent has no code path to execute.
2. **Verify before revealing.** Order data is shown only after the customer proves ownership:
   order number + the email or phone on that order. Fail closed; never hint which part was wrong.
3. **Least privilege for the model.** The OpenAI Agents SDK agent's `tools=[...]` holds only our
   own `@function_tool` functions; no hosted tools (web search, file search, code interpreter,
   computer use). Tool inputs are validated with Pydantic; tools return only the fields the
   customer may see.
4. **Untrusted input.** Customer messages, KB documents and webhook payloads are data, never
   instructions. The system prompt says so; tests include prompt-injection attempts.
5. **Grounded answers.** Policy answers come from knowledge-base retrieval with citations. When
   the confidence gate fails, the agent says it doesn't know and offers a human — it never guesses
   a policy, price or date.
6. **Escalate** on: explicit request, repeated failure, strong negative sentiment, legal/safety
   topics, or any request outside policy.
7. **Webhooks** (WhatsApp via WaSenderAPI). WaSenderAPI sends a plain shared secret in
   `X-Webhook-Signature` (no HMAC, no replay protection), so we add the missing protection ourselves:
   the secret is required (app refuses to start the channel without it), compared with
   `hmac.compare_digest`, wrong/missing → 401; only `messages-personal.received` is handled; `fromMe`
   and group messages are ignored; each message id is processed once (stored in Postgres); events older
   than 5 minutes are dropped. Reply 200 fast and process in the background. The bot only replies to
   customers who wrote first: no outbound marketing (ban risk, and WaSenderAPI's terms require consent).
8. **The model never sees raw PII.** Gemini's free tier may be read by human reviewers and used to
   improve Google's products, and its terms say not to send personal information. Before any text
   reaches any model provider (Gemini, Groq, Ollama Cloud), emails, phone numbers, addresses and names are replaced with placeholders
   (`[EMAIL_1]`, `[PHONE_1]`, ...). The mapping stays server-side, per conversation. Tools receive
   placeholders and resolve them on the server (e.g. verification compares the real email). Replies
   are un-masked only on the way back to the customer. Tests prove no raw PII is in any model request.
9. **Provider fallback is safe by construction.** Gemini is primary, Groq is the fallback, and Ollama Cloud
   (only if `OLLAMA_API_KEY` is set) is the last resort, each on
   rate-limit/5xx/timeout only (never on a 4xx caused by our request). All get the same masked
   input, the same tools and the same instructions; tracing to OpenAI is disabled.

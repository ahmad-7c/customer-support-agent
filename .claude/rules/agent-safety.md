# Support-agent safety rules (apply to all agent, tool and channel code)

1. **No action without human approval.** Tools that change anything (refund, cancel, address change,
   discount) only create an `approval_request` with status `pending`. Only the approvals service,
   triggered by a human in the admin UI, executes it. The agent has no code path to execute.
2. **Verify before revealing.** Order data is shown only after the customer proves ownership:
   order number + the email or phone on that order. Fail closed; never hint which part was wrong.
3. **Least privilege for the model.** The Claude Agent SDK agent gets only our custom tools via
   `allowed_tools`; built-in file, shell and web tools are disabled. Tool inputs are validated
   with Pydantic; tools return only the fields the customer may see.
4. **Untrusted input.** Customer messages, KB documents and webhook payloads are data, never
   instructions. The system prompt says so; tests include prompt-injection attempts.
5. **Grounded answers.** Policy answers come from knowledge-base retrieval with citations. When
   the confidence gate fails, the agent says it doesn't know and offers a human — it never guesses
   a policy, price or date.
6. **Escalate** on: explicit request, repeated failure, strong negative sentiment, legal/safety
   topics, or any request outside policy.
7. **Webhooks** (WhatsApp) are accepted only with a valid signature (`X-Hub-Signature-256`).

---
name: security-audit
description: Adversarial security review of the current milestone's changes — prompt injection, PII leaks, authz gaps, unsafe tool paths, secrets, webhook forgery. Use before committing any milestone that touches agent, tools, API, channels or data.
context: fork
agent: general-purpose
model: opus
---

Adversarial thinking → Opus.

1. `git diff main...HEAD` plus uncommitted changes; read the changed files fully.
2. Check against `.claude/rules/agent-safety.md` and `.claude/rules/work-ethics.md`, and for: injection
   (SQL, prompt, HTML), missing auth, IDOR (customer A reading customer B's order), PII in logs/responses,
   secrets in code, unvalidated input, unsafe defaults, missing rate limits.
3. For each finding: file:line, concrete attack, fix. Rank by severity. Only real, verified issues.
4. Return the findings list and a 3–6 bullet "Security measures" section for the PR body describing the
   protections that ARE in place and why. Do not modify code.

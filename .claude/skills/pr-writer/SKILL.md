---
name: pr-writer
description: Write the pull request description for the milestone about to be committed, in plain simple words, into .claude/pr/PR_BODY.md. Use right before every milestone commit.
context: fork
agent: general-purpose
model: haiku
---

Plain-language writing from a diff → Haiku (cheap and fast).

1. Read `git diff --cached --stat`, `git diff --cached`, and any notes passed in (security findings,
   Agents SDK lesson draft).
2. Fill **every** heading of `.github/pull_request_template.md`:
   Purpose · How I built it · Why these tools · Security measures · Outcome (customer + technical) ·
   Agents SDK lesson · How to try it.
3. Style: the reader is learning. Short sentences, no jargon without a 5-word explanation, bullets over
   paragraphs, whole body under ~60 lines. The Agents SDK lesson teaches ONE (OpenAI Agents SDK) concept with a tiny snippet.
4. Write the result to `.claude/pr/PR_BODY.md` (create the folder if needed). Never include secrets,
   real customer data, or the contents of `.env`.

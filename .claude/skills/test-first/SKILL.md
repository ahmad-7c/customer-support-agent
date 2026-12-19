---
name: test-first
description: Write the failing tests for a feature BEFORE its code (TDD red step). Use at the start of every milestone or behaviour change.
context: fork
agent: general-purpose
model: sonnet
---

Precise, fast test writing from a spec → Sonnet.

Input: the behaviour to build (from the milestone in CLAUDE.md).

1. Read existing tests in `tests/` for fixtures and style. Reuse `tests/conftest.py` fixtures.
2. Write tests that describe behaviour, not implementation: happy path, edge cases, and the
   **security cases** from `.claude/rules/agent-safety.md` that apply (wrong verification, injection
   text, unauthorized action, missing signature).
3. Database behaviour → `@pytest.mark.integration` against real Postgres. AI providers → the fake
   implementation of the provider interface; never the network.
4. Run `uv run pytest <files>` and confirm every new test FAILS for the right reason
   (missing feature, not a typo or import error in the test).
5. Return: list of tests, one line each on what they prove, and the failing output summary.
   Do not write production code.

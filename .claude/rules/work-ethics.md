# Work ethics (agreed with the project owner; non-negotiable)

## Test-first (TDD)
- For every behaviour: write the failing test first, run it and **see it fail**, then write the
  smallest code that makes it pass, then refactor.
- Nothing is committed while any check fails. Never skip, xfail or delete a test to get green.
- Real Postgres for anything touching the database (`@pytest.mark.integration`). Fakes only for
  external AI providers, behind the same interface as the real client.

## Autonomy
- Work through the milestones in CLAUDE.md without stopping for approval; the owner reviews
  through pull requests.
- Still stop and ask before: spending money, changing the agreed architecture or a security
  decision, or anything irreversible outside this repo.

## Code quality
- `ruff check`, `ruff format --check`, `mypy --strict` and `pytest` must pass before every commit
  (the pre-commit guard enforces it).
- Small, focused commits: one milestone or one logical step per commit.
  Conventional messages: `feat:`, `fix:`, `test:`, `docs:`, `chore:`, `refactor:`.
- Typed code, no dead code, no commented-out code, no `print` (use `logging`).

## Secrets and customer data
- Secrets live only in `.env` (git-ignored). Code reads them through `Settings`; never hard-code,
  log or echo them. Never read `.env` itself.
- Never commit with `--no-verify`, never force-push, never push to `main` directly, never merge PRs.
- Customer PII (email, phone, address, names) is masked in logs. Never send PII to a free-tier
  AI API (free tiers may train on inputs) — mask it first.
- Test data is fake. Never put real customer data in the repo.

## Docs
- Update README / CLAUDE.md / docstrings in the **same** PR as the code they describe.
- Every PR body follows `.github/pull_request_template.md`, in plain, simple words, and includes
  a short **Agents SDK lesson** (OpenAI Agents SDK).

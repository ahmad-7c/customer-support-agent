---
name: dev-env-setup
description: Set up or change the developer environment — uv dependencies, ruff/mypy/pytest config, pre-commit, docker-compose services, GitHub Actions CI. Use when adding a dependency, a service, or a CI step.
context: fork
agent: general-purpose
model: sonnet
---

Configuration work: well-known patterns, moderate reasoning → Sonnet.

1. Read `pyproject.toml`, `docker-compose.yml`, `.github/workflows/ci.yml`, `.pre-commit-config.yaml`.
2. Dependencies only through `uv add` / `uv add --dev` (keeps `uv.lock` in sync; CI runs `uv sync --locked`).
3. New services: bind ports to `127.0.0.1`, read credentials from `.env` with `${VAR:?}`, add a healthcheck.
   Mirror every service needed by tests in the CI `services:` block.
4. New secrets: add the **name** with an empty value to `.env.example`, never a real value.
5. Verify: `uv sync`, `uv run ruff check .`, `uv run mypy`, `uv run pytest`.
6. Report what changed and why in ≤10 lines. Do not commit — the main session commits.

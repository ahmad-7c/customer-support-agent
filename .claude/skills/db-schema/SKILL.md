---
name: db-schema
description: Design or change the Postgres schema — SQLAlchemy 2.0 models, Alembic migrations, seed data for the custom commerce store. Use for any table, column, index or constraint change.
context: fork
agent: general-purpose
model: sonnet
---

Structured, well-known patterns → Sonnet.

1. Models in `src/support_agent/db/models/`, SQLAlchemy 2.0 typed style (`Mapped[...]`, `mapped_column`).
2. Money as integer minor units (`amount_cents`) + currency; never float. Timestamps `timestamptz`.
   UUID primary keys. Enums as Postgres enums or checked strings.
3. Integrity in the database, not only in code: FKs, `NOT NULL`, `CHECK` constraints, unique indexes.
4. One Alembic migration per change (`uv run alembic revision --autogenerate -m "..."`), then **read and
   fix** the generated file. It must upgrade and downgrade cleanly.
5. Seed data is fake (Faker), deterministic (fixed seed), and idempotent.
6. Integration tests: `alembic upgrade head` on the test DB, constraints reject bad data.
7. Return a short summary of tables/columns and why. Do not commit.

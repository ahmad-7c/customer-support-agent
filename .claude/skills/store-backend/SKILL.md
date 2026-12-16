---
name: store-backend
description: Build the brand's own commerce backend — products, inventory, customers, orders, shipments, returns, refunds — as a service layer plus FastAPI routes. Use for any store business logic or /store endpoint.
context: fork
agent: general-purpose
model: sonnet
---

Standard business logic and CRUD → Sonnet.

1. Layering: routes (`api/routes/`) → services (`store/services/`) → models. Routes hold no business logic;
   services take a `Session` and return Pydantic schemas, never ORM objects.
2. State changes (order status, refund) are explicit transitions with validation of the current state.
3. Every mutating service is called **only** by the approvals service or admin routes — never by agent tools
   (see `.claude/rules/agent-safety.md` rule 1).
4. Input validation with Pydantic (lengths, formats, positive amounts). Paginate list endpoints.
5. Admin/internal routes require auth (API key header for now); customer-facing data is filtered to
   fields a customer may see.
6. Tests first (use the `test-first` skill output), then implement until green. Do not commit.

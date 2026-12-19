"""FastAPI application entry point.

Run locally:  uv run uvicorn support_agent.api.main:app --reload
"""

from fastapi import FastAPI

# docs_url stays on for development; it will be gated behind config before deployment (M9).
app = FastAPI(title="Customer Support Agent", version="0.1.0")


@app.get("/health", tags=["ops"])
def health() -> dict[str, str]:
    """Liveness check. Deliberately touches nothing external, so it is fast and can't leak."""
    return {"status": "ok"}

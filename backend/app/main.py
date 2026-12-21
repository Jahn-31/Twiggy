"""FastAPI entry point. Routes for auth, commerce, /mcp and Genie are added in later steps."""

from fastapi import FastAPI

from app.config import settings

app = FastAPI(title="Twiggy Genie API", version="0.1.0")


@app.get("/health")
def health() -> dict:
    # enforce_hours is shown here so it can be checked on the live site before submitting
    return {"status": "ok", "enforce_hours": settings.enforce_hours}

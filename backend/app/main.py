"""FastAPI entry point. Commerce, /mcp and Genie routes are added in later steps."""

from fastapi import FastAPI

from app.auth.routes import router as auth_router
from app.config import settings

app = FastAPI(title="Twiggy Genie API", version="0.1.0")
app.include_router(auth_router)


@app.get("/health")
def health() -> dict:
    # enforce_hours is shown here so it can be checked on the live site before submitting
    return {"status": "ok", "enforce_hours": settings.enforce_hours}

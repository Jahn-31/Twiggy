"""FastAPI entry point. /mcp and Genie routes are added in later steps."""

from fastapi import FastAPI

from app.auth.eval_token import router as eval_router
from app.auth.routes import router as auth_router
from app.auth.token_routes import router as token_router
from app.commerce.routes import router as commerce_router
from app.config import settings
from app.errors import AppError, app_error_handler

app = FastAPI(title="Twiggy Genie API", version="0.1.0")
app.include_router(auth_router)
app.include_router(token_router)
app.include_router(eval_router)
app.include_router(commerce_router)
app.add_exception_handler(AppError, app_error_handler)


@app.get("/health")
def health() -> dict:
    # Shown so the live site's settings can be checked at a glance (D-001, D-017)
    return {"status": "ok", "enforce_hours": settings.enforce_hours, "sim_speed": settings.sim_speed}

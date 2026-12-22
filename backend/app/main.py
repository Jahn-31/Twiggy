"""FastAPI entry point. Genie routes are added in a later step."""

from fastapi import FastAPI

from app.auth.eval_token import router as eval_router
from app.auth.routes import router as auth_router
from app.auth.token_routes import router as token_router
from app.commerce.routes import router as commerce_router
from app.config import settings
from app.errors import AppError, app_error_handler
from app.mcp_server.endpoint import mcp_endpoint

app = FastAPI(title="Twiggy Genie API", version="0.1.0")
app.include_router(auth_router)
app.include_router(token_router)
app.include_router(eval_router)
app.include_router(commerce_router)
app.add_exception_handler(AppError, app_error_handler)
# Both spellings, without a redirect: some MCP clients add a trailing slash and fail on a redirected POST
app.add_route("/mcp", mcp_endpoint)
app.add_route("/mcp/", mcp_endpoint)


@app.get("/health")
def health() -> dict:
    # Shown so the live site's settings can be checked at a glance (D-001, D-017)
    return {"status": "ok", "enforce_hours": settings.enforce_hours, "sim_speed": settings.sim_speed}

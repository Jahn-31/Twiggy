"""The /mcp endpoint: bearer-token check in front of the SDK's Streamable HTTP transport.

- A missing, unknown or revoked token is a 401 before the request reaches MCP,
  so without a token not even the tool list is visible.
- The token is resolved by the same function the REST API uses (D-010) and the
  user id is put in a context variable for the tools. Tools never take a user
  from their arguments.
- Stateless and JSON responses: each request stands alone and nothing is kept
  in server memory, so any serverless instance can answer any request (D-013).
- A fresh session manager per request. The SDK normally starts it in the app's
  lifespan, which serverless hosts may not run; per request, it works anywhere.
  Stateless mode creates a new transport per request anyway, so this costs little.
"""

import json
import logging

import anyio.to_thread
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import Receive, Scope, Send

from app.auth.current_user import user_from_api_token
from app.config import settings
from app.db.session import get_session
from app.errors import AppError
from app.mcp_server.tools import current_user_id, mcp


# The SDK logs "session manager started/shutting down" at INFO; per request that is noise.
logging.getLogger("mcp.server.streamable_http_manager").setLevel(logging.WARNING)


def _public_hosts() -> list[str]:
    """PUBLIC_HOST plus the hostnames Vercel sets for this deployment, without duplicates."""
    candidates = [settings.public_host, settings.vercel_project_production_url, settings.vercel_url]
    return list(dict.fromkeys(h.strip().lower() for h in candidates if h and h.strip()))


def _security() -> TransportSecuritySettings:
    """Accept requests addressed to localhost or the live site only (DNS-rebinding protection)."""
    hosts = ["127.0.0.1", "127.0.0.1:*", "localhost", "localhost:*", "[::1]", "[::1]:*"]
    origins = ["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"]
    for host in _public_hosts():
        hosts += [host, f"{host}:*"]
        origins += [f"https://{host}"]
    return TransportSecuritySettings(allowed_hosts=hosts, allowed_origins=origins)


def _resolve_user_id(token: str):
    db = get_session()
    try:
        user = user_from_api_token(db, token)
        return user.id if user else None
    finally:
        db.close()


async def _send_unauthorized(send: Send, message: str) -> None:
    body = json.dumps({"error": AppError("UNAUTHORIZED", message).as_dict()}).encode()
    await send({"type": "http.response.start", "status": 401, "headers": [
        (b"content-type", b"application/json"), (b"www-authenticate", b"Bearer"),
        (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})


class McpEndpoint:
    """ASGI app mounted at /mcp and /mcp/. A class, not a function, so Starlette passes
    every HTTP method straight through instead of treating it as a GET-only handler."""

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        await _handle(scope, receive, send)


async def _handle(scope: Scope, receive: Receive, send: Send) -> None:
    headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope.get("headers", [])}
    scheme, _, token = headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        await _send_unauthorized(send, "Missing bearer token.")
        return
    user_id = await anyio.to_thread.run_sync(_resolve_user_id, token.strip())
    if user_id is None:
        await _send_unauthorized(send, "Invalid or revoked token.")
        return

    # Build the transport for this request. streamable_http_app() creates a new session
    # manager and stores it on the server; it is read back immediately, with no await in
    # between, so concurrent requests can't pick up each other's manager.
    mcp.streamable_http_app(streamable_http_path="/", stateless_http=True, json_response=True,
                            transport_security=_security())
    manager = mcp.session_manager

    reset = current_user_id.set(user_id)
    try:
        async with manager.run():
            await manager.handle_request(scope, receive, send)
    finally:
        current_user_id.reset(reset)


mcp_endpoint = McpEndpoint()

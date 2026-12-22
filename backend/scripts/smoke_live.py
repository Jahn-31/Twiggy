"""Smoke test for a running Twiggy server: the same path a grader takes.

Usage (from backend/):  uv run python -m scripts.smoke_live https://your-site.vercel.app
                        uv run python -m scripts.smoke_live http://127.0.0.1:8000

Steps: /health, POST /api/eval/token, MCP tools/list, then over MCP:
search -> menu -> add -> preview -> a placed order with a fake confirmation id (must fail)
-> place with the real id -> the same id again (must fail) -> track -> cancel.
Uses only the standard library. Stops at the first failed check and exits 1.
The token is never printed. The order it places is cancelled at the end.
"""

import json
import sys
import time
import urllib.error
import urllib.request

PROFILE = {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 1500}
EXPECTED_TOOLS = {"search_restaurants", "get_menu", "add_to_cart", "update_cart_item", "clear_cart",
                  "view_cart", "preview_order", "place_order", "track_order", "cancel_order"}


def request(method: str, url: str, body: dict | None = None, headers: dict | None = None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Content-Type": "application/json", "User-Agent": "twiggy-smoke", **(headers or {})})
    started = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            status, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        status, raw = e.code, e.read()
    ms = (time.perf_counter() - started) * 1000
    return status, (json.loads(raw) if raw else None), ms


class Smoke:
    def __init__(self, base: str):
        self.base = base.rstrip("/")
        self.token = ""
        self.rpc_id = 0

    def check(self, ok: bool, label: str, ms: float, detail: str = "") -> None:
        print(f"{'PASS' if ok else 'FAIL'}  {label:<38} {ms:6.0f} ms  {detail}")
        if not ok:
            sys.exit(1)

    def mcp(self, method: str, params: dict | None = None):
        self.rpc_id += 1
        status, body, ms = request("POST", f"{self.base}/mcp", {
            "jsonrpc": "2.0", "id": self.rpc_id, "method": method, "params": params or {}}, {
            "Authorization": f"Bearer {self.token}", "Accept": "application/json, text/event-stream"})
        if status != 200 or "result" not in (body or {}):
            self.check(False, f"MCP {method}", ms, f"HTTP {status}: {body}")
        return body["result"], ms

    def tool(self, name: str, **args):
        """Returns (ok, data, ms): data is the structured result, or the error object."""
        result, ms = self.mcp("tools/call", {"name": name, "arguments": args})
        if result.get("isError"):
            text = result["content"][0]["text"] if result.get("content") else "{}"
            return False, json.loads(text).get("error", {}), ms
        return True, result.get("structuredContent"), ms

    def run(self) -> None:
        status, body, ms = request("GET", f"{self.base}/health")
        self.check(status == 200 and body.get("status") == "ok", "GET /health", ms, json.dumps(body))

        status, body, ms = request("POST", f"{self.base}/api/eval/token", PROFILE)
        self.check(status == 200 and str(body.get("token", "")).startswith("twg_"),
                   "POST /api/eval/token", ms, "token received (not shown)")
        self.token = body["token"]

        status, _, ms = request("POST", f"{self.base}/mcp", {"jsonrpc": "2.0", "id": 0, "method": "tools/list"},
                                {"Accept": "application/json, text/event-stream"})
        self.check(status == 401, "MCP without token is refused", ms, f"HTTP {status}")

        result, ms = self.mcp("tools/list")
        names = {t["name"] for t in result["tools"]}
        self.check(names == EXPECTED_TOOLS, "MCP tools/list", ms, f"{len(names)} tools")

        ok, data, ms = self.tool("search_restaurants", limit=5)
        # Outside opening hours still takes orders unless ENFORCE_HOURS is on; CLOSED never does
        orderable = [r for r in (data or {}).get("restaurants", [])
                     if r["status"] != "CLOSED" and r["matching_dishes"]]
        self.check(ok and bool(orderable), "search_restaurants", ms,
                   f"{len(orderable)} orderable, filters={data['filters'] if data else None}")

        restaurant = orderable[0]
        ok, menu, ms = self.tool("get_menu", restaurant_id=restaurant["restaurant_id"])
        safe = [d for d in (menu or {}).get("dishes", []) if d["safe_for_you"]]
        unsafe_listed = [d for d in (menu or {}).get("dishes", []) if not d["safe_for_you"]]
        self.check(ok and bool(safe), "get_menu", ms,
                   f"{restaurant['restaurant_id']}: {len(safe)} safe, {len(unsafe_listed)} blocked")

        if unsafe_listed:
            ok, err, ms = self.tool("add_to_cart", dish_id=unsafe_listed[0]["dish_id"], quantity=1)
            self.check(not ok and err.get("code") in {"ALLERGEN_CONFLICT", "DIET_CONFLICT"},
                       "unsafe dish is refused", ms, err.get("code", ""))

        dish = min(safe, key=lambda d: d["price"])
        ok, cart, ms = self.tool("add_to_cart", dish_id=dish["dish_id"], quantity=1, replace_cart=True)
        self.check(ok and cart["total"] == dish["price"], "add_to_cart", ms, f"total={cart and cart['total']}")

        ok, preview, ms = self.tool("preview_order")
        self.check(ok and preview["confirmation_id"].startswith("cnf_"), "preview_order", ms,
                   f"total={preview and preview['total']}, eta={preview and preview['eta_minutes']} min")

        ok, err, ms = self.tool("place_order", confirmation_id="cnf_made_up")
        self.check(not ok and err.get("code") == "CONFIRMATION_INVALID", "place_order with a fake id", ms,
                   err.get("code", ""))

        ok, order, ms = self.tool("place_order", confirmation_id=preview["confirmation_id"])
        self.check(ok and order["status"] == "PLACED", "place_order", ms, f"status={order and order['status']}")

        ok, err, ms = self.tool("place_order", confirmation_id=preview["confirmation_id"])
        self.check(not ok and err.get("code") == "CONFIRMATION_USED", "same confirmation id twice", ms,
                   err.get("code", ""))

        ok, tracked, ms = self.tool("track_order")
        self.check(ok and tracked["order_id"] == order["order_id"], "track_order (latest)", ms,
                   f"status={tracked and tracked['status']}")

        ok, cancelled, ms = self.tool("cancel_order", order_id=order["order_id"])
        self.check(ok and cancelled["status"] == "CANCELLED", "cancel_order", ms,
                   f"status={cancelled and cancelled['status']}")
        print("All checks passed.")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    Smoke(sys.argv[1]).run()

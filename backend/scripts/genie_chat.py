"""Chat with Genie from a terminal, against a local or live server.

Usage (from backend/):
  uv run python -m scripts.genie_chat http://127.0.0.1:8000
  uv run python -m scripts.genie_chat https://twiggy-mocha.vercel.app --diet veg --allergens peanut --budget 800

Gets an eval token for the given profile, then each line you type is one message.
Text streams as it arrives; tool calls and results are shown in brackets; after each
turn: model calls, tool calls, tokens, cost and time. Empty line or Ctrl+C to quit.
The token is never printed.
"""

import argparse
import json
import sys
import urllib.error
import urllib.request


def post(url: str, body: dict, token: str | None = None):
    headers = {"Content-Type": "application/json", "User-Agent": "twiggy-genie-chat"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
    return urllib.request.urlopen(req, timeout=90)


def events(resp):
    """Parse a Server-Sent Events stream into (event, data) pairs."""
    name, data = None, None
    for raw in resp:
        line = raw.decode("utf-8").rstrip("\r\n")
        if line.startswith("event: "):
            name = line[7:]
        elif line.startswith("data: "):
            data = json.loads(line[6:])
        elif not line and name:
            yield name, data
            name, data = None, None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("base")
    ap.add_argument("--diet", default="veg")
    ap.add_argument("--allergens", default="")
    ap.add_argument("--city", default="Bengaluru")
    ap.add_argument("--budget", type=int)
    a = ap.parse_args()
    base = a.base.rstrip("/")

    profile = {"diet": a.diet, "allergens": a.allergens, "city": a.city}
    if a.budget:
        profile["budget"] = a.budget
    token = json.load(post(f"{base}/api/eval/token", profile))["token"]
    print(f"Profile: {profile}. Type a message (empty line to quit).")

    conversation_id = None
    while True:
        try:
            text = input("\nyou> ").strip()
        except (EOFError, KeyboardInterrupt):
            break
        if not text:
            break
        body = {"message": text}
        if conversation_id:
            body["conversation_id"] = conversation_id
        try:
            resp = post(f"{base}/api/genie/chat", body, token)
        except urllib.error.HTTPError as e:
            print(f"[HTTP {e.code}] {e.read().decode()}")
            continue
        print("genie> ", end="", flush=True)
        for name, data in events(resp):
            if name == "conversation":
                conversation_id = data["conversation_id"]
            elif name == "text":
                print(data["text"], end="", flush=True)
            elif name == "tool_call":
                print(f"\n  [call {data['name']} {json.dumps(data['input'], ensure_ascii=False)}]", flush=True)
            elif name == "tool_result":
                detail = "ok" if data["ok"] else data["error"]["code"]
                print(f"  [{data['name']} -> {detail}]", flush=True)
            elif name == "error":
                print(f"\n  [error {data['code']}: {data['message']}]")
            elif name == "done":
                print(f"\n  ({data['llm_calls']} model calls, {data['tool_calls']} tool calls, "
                      f"{data['input_tokens']}+{data['cache_read_tokens']} cached in / {data['output_tokens']} out, "
                      f"${data['cost_usd']}, {data['ms']} ms)")


if __name__ == "__main__":
    sys.exit(main())

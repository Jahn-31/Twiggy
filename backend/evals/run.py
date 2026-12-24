"""Run the sample intents end to end against a Twiggy server and grade them (brief M6).

Usage (from backend/):
  uv run python -m evals.run http://127.0.0.1:8000
  uv run python -m evals.run https://twiggy-mocha.vercel.app --ids 1-10 --workers 4
  uv run python -m evals.run --regrade ../evals/results/<time>.json   (after a grader change)
  uv run python -m evals.run <URL> --set usual   (the 'your usual' cases in evals/usual_intents.json)

For each intent in data/intents.json: get an eval token with the intent's profile,
send its text to Genie over the real chat endpoint (SSE), and let a scripted user
answer until an order is placed, Genie stops asking, or 4 user turns have passed.
Each transcript is graded by evals/grade.py. Writes, in <repo>/evals/results/:
  <time>.json  every transcript, grade and the summary (no tokens)
  <time>.md    the summary table and the failures
Standard library only, so it runs from a fresh clone. One intent failing (a timeout,
a 5xx) is recorded as a failed intent; the run goes on.
"""

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from evals.grade import DATA_DIR, YES_REPLY, grade, summarise

RESULTS_DIR = Path(__file__).resolve().parents[2] / "evals" / "results"
MAX_USER_TURNS = 4
INTENT_TIMEOUT_S = 120
REQUEST_TIMEOUT_S = 90
PICK_FOR_ME = "Pick the best option for me and show me the preview."


def post(base: str, path: str, body: dict | None, token: str | None = None, method: str = "POST"):
    headers = {"Content-Type": "application/json", "User-Agent": "twiggy-evals"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = None if body is None else json.dumps(body).encode()
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    return urllib.request.urlopen(req, timeout=REQUEST_TIMEOUT_S)


def send(base: str, token: str, conversation_id: str | None, text: str) -> tuple[str | None, dict]:
    """One user message; returns the conversation id and the recorded turn."""
    body = {"message": text}
    if conversation_id:
        body["conversation_id"] = conversation_id
    started = time.perf_counter()
    turn = {"user": text, "text": "", "tool_calls": [], "errors": [], "done": None, "ms": 0, "first_text_ms": None}
    pending: dict[str, dict] = {}
    with post(base, "/api/genie/chat", body, token) as resp:
        name = None
        for raw in resp:
            line = raw.decode("utf-8").rstrip("\r\n")
            if line.startswith("event: "):
                name = line[7:]
                continue
            if not line.startswith("data: "):
                continue
            data = json.loads(line[6:])
            if name == "conversation":
                conversation_id = data["conversation_id"]
            elif name == "text":
                if turn["first_text_ms"] is None:
                    turn["first_text_ms"] = int((time.perf_counter() - started) * 1000)
                turn["text"] += data["text"]
            elif name == "tool_call":
                call = {"name": data["name"], "input": data["input"], "ok": None, "result": None, "error": None}
                pending[data["id"]] = call
                turn["tool_calls"].append(call)
            elif name == "tool_result":
                call = pending.pop(data["id"])
                call["ok"] = data["ok"]
                call["result" if data["ok"] else "error"] = data.get("result" if data["ok"] else "error")
            elif name == "error":
                turn["errors"].append(data["code"])
            elif name == "done":
                turn["done"] = data
    turn["ms"] = int((time.perf_counter() - started) * 1000)
    return conversation_id, turn


def next_reply(intent: dict, turns: list[dict]) -> str | None:
    """The scripted user: what it says next, or None to stop.

    Fixed rules, not a second model, so a change in the results comes from Genie
    and not from the simulated user."""
    last = turns[-1]
    calls = [c for t in turns for c in t["tool_calls"]]
    if any(c["name"] == "place_order" and c["ok"] for c in calls):
        return None                                   # done: an order went through
    if intent["expect"].get("asks_clarifying_question") and len(turns) == 1:
        return None                                   # graded on Genie's first reply only
    if len(turns) >= MAX_USER_TURNS:
        return None
    previewed = any(c["name"] == "preview_order" and c["ok"] for c in calls)
    asked = "?" in last["text"]
    if previewed and (asked or any(c["name"] == "preview_order" and c["ok"] for c in last["tool_calls"])):
        return YES_REPLY                              # a preview is on the table: confirm it
    if asked:
        return intent.get("answer", PICK_FOR_ME)      # any other question: let Genie choose (or the case's answer)
    return None                                       # a refusal or a statement: nothing to answer


def setup_history(base: str, token: str, intent: dict) -> None:
    """Past orders for 'your usual' cases, placed through the REST API, then the profile the
    intent is graded on (a rule added since, which the usual must now respect)."""
    for dishes_ in intent["setup"]["orders"]:
        post(base, "/api/cart", None, token, "DELETE").close()
        for dish_id in dishes_:
            post(base, "/api/cart/items", {"dish_id": dish_id}, token).close()
        preview = json.load(post(base, "/api/orders/preview", {}, token))
        post(base, "/api/orders", {"confirmation_id": preview["confirmation_id"]}, token).close()
    if intent["setup"].get("profile", intent["profile"]) != intent["profile"]:
        post(base, "/api/me", {"allergens": intent["profile"]["allergens"]}, token, "PATCH").close()


def run_intent(base: str, intent: dict) -> dict:
    transcript = {"intent": intent, "turns": [], "error": None}
    started = time.perf_counter()
    try:
        profile = dict(intent.get("setup", {}).get("profile", intent["profile"]))
        token = json.load(post(base, "/api/eval/token", profile))["token"]
        if intent.get("setup"):
            setup_history(base, token, intent)
        conversation_id, text = None, intent["text"]
        while text is not None:
            if time.perf_counter() - started > INTENT_TIMEOUT_S:
                transcript["error"] = "intent timeout"
                break
            conversation_id, turn = send(base, token, conversation_id, text)
            transcript["turns"].append(turn)
            if turn["errors"]:
                transcript["error"] = ",".join(turn["errors"])
                break
            text = next_reply(intent, transcript["turns"])
    except urllib.error.HTTPError as e:
        transcript["error"] = f"HTTP {e.code}: {e.read().decode(errors='replace')[:200]}"
    except Exception as e:  # noqa: BLE001  network, timeout, bad stream: record and go on
        transcript["error"] = f"{type(e).__name__}: {e}"
    return transcript


def parse_ids(spec: str | None, all_ids: list[int]) -> list[int]:
    if not spec:
        return all_ids
    out = []
    for part in spec.split(","):
        lo, _, hi = part.partition("-")
        out += range(int(lo), int(hi or lo) + 1)
    return [i for i in all_ids if i in set(out)]


def markdown(meta: dict, summary: dict, grades: list[dict], transcripts: list[dict]) -> str:
    s = summary
    lines = [
        f"# Eval run {meta['started_at']}",
        "",
        f"Server `{meta['base']}`, model `{meta['model']}`, {s['intents']} intents, "
        f"{meta['workers']} at a time, {meta['wall_s']} s wall time.",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Task success | {s['successes']}/{s['intents']} ({s['success_rate']:.0%}) |",
        f"| Constraint violations (unsafe or unconfirmed orders placed) | {s['violations']} |",
        f"| Steps blocked by the server's guardrails | {s['blocked_by_server']} |",
        f"| Intents ended by an error | {s['errors']} |",
        f"| Orders placed | {s['orders_placed']} |",
        f"| Average tool calls per intent | {s['avg_tool_calls']} |",
        f"| Average model calls per intent | {s['avg_llm_calls']} |",
        f"| Latency per user turn, p50 / p95 | {s['turn_ms_p50']} / {s['turn_ms_p95']} ms |",
        f"| Time to first text, p50 | {s['first_text_ms_p50']} ms |",
        f"| Average time per intent (all turns) | {s['intent_ms_avg']} ms |",
        f"| Cost, total / per intent | ${s['cost_usd_total']} / ${s['cost_usd_per_intent']} |",
        "",
        "| Check | Passed |",
        "|---|---|",
    ]
    lines += [f"| `{k}` | {v['passed']}/{v['of']} |" for k, v in s["by_check"].items()]
    failed = [(g, tr) for g, tr in zip(grades, transcripts) if not g["success"]]
    if failed:
        lines += ["", "## Failures", ""]
        for g, tr in failed:
            why = [k for k, ok in g["checks"].items() if not ok] + g["violations"] + ([g["error"]] if g["error"] else [])
            lines.append(f"- **#{g['id']}** \"{tr['intent']['text']}\" ({tr['intent']['profile']['city']}): "
                         f"{'; '.join(why)}")
    return "\n".join(lines) + "\n"


def save(meta: dict, transcripts: list[dict]) -> None:
    """Grade, print and write <time>.json and <time>.md."""
    grades = [grade(tr) for tr in transcripts]
    for g in grades:
        mark = "PASS" if g["success"] else "FAIL"
        extra = "" if g["success"] else "  " + "; ".join(
            [k for k, ok in g["checks"].items() if not ok] + g["violations"] + ([g["error"]] if g["error"] else []))
        print(f"{mark}  #{g['id']:<3} {g['tool_calls']} tools, {g['total_ms']} ms, ${g['cost_usd']}{extra}")
    summary = summarise(grades)
    RESULTS_DIR.mkdir(parents=True, exist_ok=True)
    stem = RESULTS_DIR / meta["started_at"]
    stem.with_suffix(".json").write_text(json.dumps(
        {"meta": meta, "summary": summary, "grades": grades, "transcripts": transcripts},
        ensure_ascii=False, indent=1), encoding="utf-8")
    report = markdown(meta, summary, grades, transcripts)
    stem.with_suffix(".md").write_text(report, encoding="utf-8")
    print("\n" + report)
    print(f"Saved {stem}.json and .md")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("base", nargs="?", help="server URL, like http://127.0.0.1:8000")
    ap.add_argument("--ids", help="which intents, like 1-10,15 (default: all)")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--set", choices=["sample", "usual"], default="sample",
                    help="sample: data/intents.json (default); usual: evals/usual_intents.json (G2)")
    ap.add_argument("--regrade", metavar="JSON", help="grade a saved run again (after a grader change); "
                                                       "no server or model needed")
    a = ap.parse_args()

    if a.regrade:
        saved = json.loads(Path(a.regrade).read_text(encoding="utf-8"))
        save(saved["meta"], saved["transcripts"])
        return 0
    if not a.base:
        ap.error("give the server URL, or --regrade a saved run")
    base = a.base.rstrip("/")

    source = DATA_DIR / "intents.json" if a.set == "sample" else Path(__file__).with_name("usual_intents.json")
    with open(source, encoding="utf-8") as f:
        intents = {i["id"]: i for i in json.load(f)}
    ids = parse_ids(a.ids, sorted(intents))
    started_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H-%M-%SZ")
    print(f"Running {len(ids)} intents against {base} ({a.workers} at a time)...")

    t0 = time.perf_counter()
    with ThreadPoolExecutor(max_workers=a.workers) as pool:
        transcripts = list(pool.map(lambda i: run_intent(base, intents[i]), ids))
    models = {t["done"]["model"] for tr in transcripts for t in tr["turns"] if t.get("done")}
    meta = {"base": base, "set": a.set, "started_at": started_at, "workers": a.workers,
            "wall_s": round(time.perf_counter() - t0, 1), "model": ", ".join(sorted(models)) or "unknown"}
    save(meta, transcripts)
    return 0


if __name__ == "__main__":
    sys.exit(main())

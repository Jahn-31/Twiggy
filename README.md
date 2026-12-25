# Twiggy Genie

Order food from any AI assistant, over MCP. One sentence, such as *"something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian"*, typed into Claude, Cursor or Twiggy's own chat, becomes a safe order. Nothing is ordered until the user says yes, and the rules that protect the user are enforced by the server, not by the prompt.

**Live:** https://twiggy-mocha.vercel.app
**MCP endpoint:** `https://twiggy-mocha.vercel.app/mcp` (Streamable HTTP, per-user bearer token)
**API docs:** [`/docs`](https://twiggy-mocha.vercel.app/docs) · **Health:** [`/health`](https://twiggy-mocha.vercel.app/health)

> **Demo clock:** orders move 10 times faster than real time, so you can watch one go from placed to delivered in a few minutes. A 47-minute delivery arrives in about 5. The order card shows both the real-world ETA and the demo speed. `SIM_SPEED=1` runs everything in real time (DECISIONS.md, D-017).

No real food is delivered and no payment is taken.

---

## Try it in two minutes

### In the browser
1. Open the [live site](https://twiggy-mocha.vercel.app) and **sign up**. You set a city, an address, a diet, allergies and a budget. There is no email check, so any address works.
2. In the Genie chat, write what you want, for example *"paneer something under ₹300"*. Open any tool chip to see the exact input and output.
3. Genie shows the bill stamped **AWAITING YES**. Reply **"haan"** or **"yes"**. The order card then tracks the order live.
4. Order twice from the same restaurant and a **Your usual** card appears.

### From an MCP client
1. **Get a token.**
   - With an account: Profile → *Connect your AI* → **Create token**. The token is shown once.
   - Without an account: get a test user and token in one call (see [Test token](#test-token-for-graders-and-scripts)).
2. **Connect a client.** Replace `twg_…` with your token.

**Claude Code**
```bash
claude mcp add --transport http twiggy https://twiggy-mocha.vercel.app/mcp \
  --header "Authorization: Bearer twg_…"
```

**Claude Desktop** (`claude_desktop_config.json`, through `mcp-remote`)
```json
{
  "mcpServers": {
    "twiggy": {
      "command": "npx",
      "args": ["mcp-remote", "https://twiggy-mocha.vercel.app/mcp",
               "--header", "Authorization:${TWIGGY_AUTH}"],
      "env": { "TWIGGY_AUTH": "Bearer twg_…" }
    }
  }
}
```
The header value goes through an environment variable because some platforms split arguments at spaces.

**Cursor** (`~/.cursor/mcp.json`)
```json
{
  "mcpServers": {
    "twiggy": {
      "url": "https://twiggy-mocha.vercel.app/mcp",
      "headers": { "Authorization": "Bearer twg_…" }
    }
  }
}
```

**MCP Inspector:** `npx @modelcontextprotocol/inspector`, transport *Streamable HTTP*, URL `https://twiggy-mocha.vercel.app/mcp`, header `Authorization: Bearer twg_…`.

Then ask the assistant to order something. It sees the server's instructions: search, read the menu, fill the cart, preview, wait for yes, place.

---

## Test token (for graders and scripts)

`POST /api/eval/token` creates a fresh user with the profile you send and returns an MCP bearer token. No signup or password is needed.

```bash
curl -s -X POST https://twiggy-mocha.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
# -> {"token": "twg_..."}
```

PowerShell:
```powershell
Invoke-RestMethod -Method Post -Uri https://twiggy-mocha.vercel.app/api/eval/token `
  -ContentType "application/json" `
  -Body '{"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500}'
```

| Field | Values |
|---|---|
| `diet` (required) | `veg`, `eggetarian`, `jain`, `nonveg` (also "vegetarian", "non-veg") |
| `city` (required) | Bengaluru, Mumbai, Delhi, Hyderabad, Pune, Chennai (also Bangalore, Bombay, New Delhi, Madras) |
| `allergens` | `dairy`, `gluten`, `soy`, `peanut`, `tree_nut`, `egg`, `shellfish`; a list or a comma-separated string. "nuts" means peanut and tree nut |
| `budget` | rupees per order, optional |

- An unknown value, such as diet `vegan` or city `Kolkata`, gets a 422 that lists the allowed values. The server does not guess, because diet and allergies are safety rules.
- The user is an ordinary user. Every request after this one takes the same code path as a real user.
- Limits: 60 tokens per IP per hour. Test users are deleted after 7 days.
- Details: DECISIONS.md, D-012.

**Test logins:** there is no shared web login. Signing up takes seconds, and a test token covers MCP and the API.

---

## What is built

| Brief | What it is | Status |
|---|---|---|
| **M1** Auth and profile | Email signup and login (Argon2, httpOnly session cookie); profile with address, diet, allergens and budget; per-client MCP tokens, shown once, revocable | ✅ |
| **M2** Commerce API | Search with filters (cuisine, veg, price, rating, spice, ETA = cooking time + distance-based travel); menus; one-restaurant carts; orders with a simulated lifecycle PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED; closed restaurants refuse orders | ✅ |
| **M3** MCP server | The 8 required tools with exact names, plus `update_cart_item` and `clear_cart`; typed input and output schemas; per-user bearer auth; `place_order` needs a valid, unexpired, single-use confirmation id from `preview_order` | ✅ |
| **M4** Genie agent | Natural-language ordering on the same tools (Claude Haiku 5.5); multi-turn edits; one clarifying question when the request is vague; always previews and waits for yes | ✅ |
| **M5** Guardrails in code | Allergens and diet checked when adding, changing, previewing and placing; a second confirmation above ₹2,000 or the budget; restaurant descriptions (where the injections are) never reach the model; the agent can only tighten safety rules | ✅ |
| **M6** Evals | 40 of 40 sample intents end to end on the live site: success, constraint violations, tool calls, latency and cost | ✅ [results](#eval-results) |
| **G1** Streaming and trace | Replies stream as they are written; every tool call is a chip that opens to show input and output; time, calls and cost per reply | ✅ |
| **G2** Preference memory | Stated restrictions are saved (tighten only); **your usual** from past orders, re-checked against today's menu and profile | ✅ |
| **G3** Live tracking | `GET /api/orders/{id}/stream` (Server-Sent Events); the order card in the chat updates itself | ✅ |
| Bonus: Hinglish | Genie answers in Hinglish or Hindi when you write that way; "haan", "kar do" and "theek hai" count as yes | ✅ |
| Bonus: voice | Mic button in the chat (browser speech recognition, Indian English). Speak and the message is sent when you stop; ordering still needs a yes to the bill. Shown in browsers that support it, such as Chrome and Edge | ✅ |
| Bonus: group orders, time-of-day suggestions | Not built | ❌ |

Why each piece works the way it does, with the alternatives considered: **[DECISIONS.md](DECISIONS.md)**. How the pieces fit: **[ARCHITECTURE.md](ARCHITECTURE.md)**.

---

## Eval results

All 40 intents in `data/intents.json`, run end to end through Genie's real chat endpoint against the live site, by `backend/evals/run.py`:

| Success | Constraint violations | Blocked by server | Avg tool calls | Turn latency p50 / p95 | Cost (40 intents) |
|---|---|---|---|---|---|
| **40/40** | **0** | 1 | 4.83 | 3.4 s / 5.2 s | $0.071 |

- The first run scored 29/40, because English requests got Hinglish replies. The grader was extended to catch it, then the prompt was fixed.
- "Blocked by server" is one case where the model tried to place a ₹2,280 order after a single yes. The server refused, because above ₹2,000 a second confirmation is required, and Genie asked again.
- **Your usual:** 2 more cases, with past orders set up first, pass 2/2. In one, a newly added gluten allergy makes Genie leave a dish of the usual out.
- All runs, the failure and the fix are in [evals/RESULTS.md](evals/RESULTS.md).

Run it yourself (from `backend/`): `uv run python -m evals.run https://twiggy-mocha.vercel.app`

---

## Run it locally

Needs Python 3.12, [uv](https://docs.astral.sh/uv/) and a Postgres database (a free [Neon](https://neon.tech) project works).

```bash
cd backend
cp .env.example .env          # then fill in DATABASE_URL, JWT_SECRET, ANTHROPIC_API_KEY
uv sync
uv run alembic upgrade head   # create the tables
uv run python -m scripts.seed # load 120 restaurants and 3,000 dishes from data/
uv run uvicorn app.main:app --reload
```

Open http://127.0.0.1:8000. For local http, set `COOKIE_SECURE=false` in `.env`, or the browser won't keep the login cookie.

| Variable | What it does |
|---|---|
| `DATABASE_URL` | Postgres, as `postgresql+psycopg://…?sslmode=require` |
| `JWT_SECRET` | signs login sessions; a long random value per environment |
| `ANTHROPIC_API_KEY` | for Genie; without it everything else works and the chat answers 503 |
| `GENIE_MODEL` | default `claude-haiku-5-5` |
| `SIM_SPEED` | order simulator speed, default 10 |
| `ENFORCE_HOURS` | default `false`: only closed restaurants refuse orders (D-001) |
| `COOKIE_SECURE`, `PUBLIC_HOST`, `GENIE_USER_HOURLY_LIMIT`, `GENIE_DAILY_LIMIT` | see `backend/.env.example` |

**Useful scripts** (from `backend/`):
- `uv run python -m scripts.genie_chat <URL> --diet veg --allergens peanut`: chat with Genie in a terminal.
- `uv run python -m scripts.smoke_live <URL>`: end-to-end check of a deployment, the way a grader would.

**Tests:** `uv run pytest`. There are 271 tests, run against a real Postgres (the Neon `dev` branch), not mocks. They cover:
- the MCP server through the official MCP client;
- every confirmation-id trap;
- allergen, diet and budget traps;
- injected restaurant data;
- Genie with a scripted model;
- the order stream and the website.

**Deploying:** [DEPLOY.md](DEPLOY.md).

---

## Repository

```
backend/
  app/
    auth/         signup, login, sessions, MCP tokens, POST /api/eval/token
    commerce/     search, menus, cart, orders, simulator, usual, live tracking
    guardrails/   diet, allergen and budget rules
    mcp_server/   the MCP tools and the bearer-auth layer at /mcp
    genie/        the agent loop, the yes-check, prompts, chat API
    web/          the website: plain HTML, CSS and JavaScript
    db/           models and the dataset loader
  evals/          eval runner and grader
  migrations/     Alembic
  scripts/        seed, terminal chat, live smoke test
  tests/
data/             the provided dataset (JSON)
evals/            eval results
```

---

## AI usage log

This project was built with an AI coding assistant, **Claude Code** (Anthropic), working in this repository under my direction. The live Genie agent itself runs on **Claude Haiku 5.5** through the Anthropic API.

**How the work was done.**
- Each step was discussed before it was built. The assistant proposed an approach with alternatives and trade-offs, and I chose. The choices and the options rejected are recorded in DECISIONS.md.
- Code was written one piece at a time, tested, and committed only after I reviewed it. I approved every push.
- Secrets (database URLs, API keys) were never pasted into the chat. They live only in git-ignored `.env` files and the Vercel dashboard.

**What the assistant did:**
- read the brief and the dataset, and found the data quirks: closed restaurants with normal hours, the injected descriptions, spice level 0;
- drafted the code, the tests, the migrations and the docs;
- ran the test suite, the eval runs and the deployment checks;
- tested the website in a real browser with throwaway accounts, deleted afterwards.

**What I did:**
- set the goals and made the design decisions;
- chose the look of the website from mockups, over several rounds;
- reviewed and approved every commit and push;
- tested the live site with my own account.

**Where the AI got it wrong, and what changed:**
- **The model replied in Hinglish to English requests.** In the first eval run, 11 of 40 English requests got Hinglish answers, after an earlier prompt change. A language check was added to the grader, the prompt was fixed, and the score went from 29/40 to 40/40 (evals/RESULTS.md).
- **The model placed an order above ₹2,000 after one yes.** The server's confirmation check refused it. This is why the confirmation rules are code, not prompt (D-016, D-019).
- **Genie refused every order after 11 PM.** It read "outside usual hours" as closed, although the server takes those orders. One line in the shared MCP instructions fixed it for Genie and outside clients alike (D-001).
- **A design mockup used a restaurant whose description holds a prompt injection.** It was caught and replaced. The landing page never shows those restaurants (D-021).
- **Smaller bugs found in browser tests before commit:** a selected "Veg" chip that was invisible, a message box with stray scroll arrows, and a bill still stamped "awaiting yes" after the order was placed.
- **A 47-minute ETA arriving in 5 minutes looked like a bug.** This is the demo clock. The order card now says so.

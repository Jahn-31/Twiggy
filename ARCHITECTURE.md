# Architecture

Twiggy Genie is **one FastAPI application**. It serves:

- the website;
- the Commerce REST API;
- the MCP server at `/mcp`;
- the Genie agent.

It runs as a single Python function on Vercel in Singapore, next to a Neon Postgres database in the same region. Every rule lives in one service layer, so the website, Genie and outside MCP clients get exactly the same behaviour.

Why each choice was made, with the alternatives: [DECISIONS.md](DECISIONS.md) (referred to below as D-001 … D-023).

## System diagram

```mermaid
flowchart LR
  subgraph Clients
    B["Browser<br/>website + Genie chat"]
    C["Claude / Cursor /<br/>MCP Inspector"]
    G["Graders' tests"]
  end

  subgraph Vercel["Vercel function (sin1) - one FastAPI app"]
    W["Website<br/>HTML / CSS / JS"]
    AUTH["Auth<br/>session cookie or bearer token"]
    REST["REST API<br/>/api/..."]
    MCP["MCP server /mcp<br/>stateless Streamable HTTP"]
    GENIE["Genie agent<br/>loop + yes-check"]
    TRACK["Order stream<br/>SSE"]
    SVC["Service layer<br/>catalog, cart, orders, usual"]
    GR["Guardrails<br/>diet, allergens, budget,<br/>confirmation id"]
  end

  DB[("Neon Postgres<br/>sin1")]
  LLM["Anthropic API<br/>Claude Haiku 5.5"]

  B --> W
  B -- cookie --> AUTH
  C -- bearer --> AUTH
  G -- "POST /api/eval/token, then bearer" --> AUTH
  AUTH --> REST & MCP & GENIE & TRACK
  GENIE -- "same tools, in-process" --> MCP
  GENIE <--> LLM
  REST --> SVC
  MCP --> SVC
  TRACK --> SVC
  SVC --> GR
  SVC --> DB
  GENIE --> DB
```

- **One origin.** Pages and API share a domain, so the httpOnly session cookie needs no CORS (D-007, D-013, D-021).
- **One way to identify the caller:** `get_current_user` accepts the browser's session cookie or an `Authorization: Bearer twg_…` token. A bearer token that fails is a 401, never a fallback to the cookie (D-010).
- **Genie does not have its own tools.** Its tool list *is* the MCP server's, and each call runs through the server's own `call_tool`, in-process, with the same schemas and guardrails. Genie adds two tools of its own: `get_profile`, which includes the usual order, and `update_preferences`, which can only tighten (D-019, D-022).
- **No background workers.** The order simulator is computed from timestamps whenever an order is read. Live tracking polls inside its own stream. Eval-user cleanup runs inside the token endpoint. Nothing needs an always-on process (D-013, D-017, D-023).

## Code layout

| Package | Responsibility |
|---|---|
| `app/auth` | signup, login, sessions (JWT in an httpOnly cookie), MCP tokens (SHA-256 hashed, shown once), `POST /api/eval/token`, the fixed city and area list |
| `app/commerce` | search, menus, cart, preview and orders, the simulator, **usual** (G2), **live tracking** (G3), the REST routes |
| `app/guardrails` | the diet, allergen and budget rules, and which profile changes count as loosening |
| `app/mcp_server` | the ten MCP tools, server instructions, the bearer-auth and host-check layer |
| `app/genie` | the agent loop, the yes-check (`gate.py`), prompts, the model client, the chat API |
| `app/web` | the website: plain HTML, CSS and JS, no build step |
| `app/db` | SQLAlchemy models, sessions, the dataset loader |
| `app/errors.py` | every error code with its HTTP status, message and hint |

## Data model

Ten tables hold the commerce data and two hold Genie's conversations. Money is whole rupees, and times are UTC (shown in IST).

```mermaid
erDiagram
  restaurants ||--o{ dishes : serves
  users ||--o{ api_tokens : has
  users ||--o| carts : has
  carts ||--o{ cart_items : holds
  dishes ||--o{ cart_items : in
  users ||--o{ order_confirmations : previews
  users ||--o{ orders : places
  order_confirmations ||--o| orders : "used once by"
  orders ||--|{ order_items : contains
  orders ||--|{ order_events : "moves through"
  users ||--o{ conversations : chats
  conversations ||--o{ chat_messages : contains

  restaurants {
    string id PK "R001"
    text name
    text city
    text cuisine
    time open_time
    time close_time
    bool is_open "false = takes no orders"
    float lat
    float lng
  }
  dishes {
    string id PK "D0001"
    string restaurant_id FK
    enum veg_type
    bool jain_friendly
    text_array allergens
    int price
    int prep_minutes
    int spice_level
  }
  users {
    uuid id PK
    text email UK
    text password_hash "null for eval users"
    enum diet
    text_array allergens
    int default_budget
    text city
    float lat
    float lng
  }
  api_tokens {
    uuid id PK
    string token_hash UK "SHA-256"
    enum kind "user or eval"
    string hint "last 4 chars"
    timestamp revoked_at
  }
  carts {
    uuid id PK
    uuid user_id FK "one per user"
    string restaurant_id FK "one restaurant per cart"
  }
  order_confirmations {
    string id PK "cnf_ random"
    string cart_hash "fingerprint of the cart"
    int total
    timestamp expires_at "10 minutes"
    timestamp used_at "single use"
  }
  orders {
    uuid id PK
    string confirmation_id FK, UK
    enum status
    int total
    text delivery_address "snapshot"
    int eta_minutes
    int prep_minutes
    timestamp placed_at
  }
  order_items {
    uuid order_id PK
    string dish_id PK
    text name "snapshot"
    int unit_price "snapshot"
    int quantity
  }
  order_events {
    uuid order_id FK
    enum status "unique per order"
    timestamp at
  }
  chat_messages {
    int id PK
    uuid conversation_id FK
    string role
    json content "blocks as the model API sees them"
    int input_tokens
    int output_tokens
  }
```

Design points (D-004, D-005):

- **Allergens are a Postgres array on dishes and on users,** not a join table. A dish and a profile then compare as two small sets in one rule function (`app/guardrails/rules.py`), used at every check point.
- **Orders snapshot what they need:** item names, unit prices and the address. A later menu or profile change can't rewrite history.
- **`orders.confirmation_id` is unique.** One preview can produce at most one order, even if two `place_order` calls race.
- **`order_events` has one row per status per order,** so parallel reads that move the simulator can't write duplicates.
- **Deleting a user cascades** to tokens, cart, confirmations, orders and conversations. That is how eval users are cleaned up after 7 days.
- **Migrations are Alembic, run from a laptop before deploying** code that needs them, never during a build (D-013).

## Key flows

### Ordering over MCP: the confirmation id lives in code

```mermaid
sequenceDiagram
  participant A as MCP client (any AI)
  participant S as Twiggy /mcp
  participant DB as Postgres
  A->>S: search_restaurants / get_menu
  S-->>A: restaurants with safe dishes, menus with safe_for_you and the reason, no descriptions
  A->>S: add_to_cart(dish_id)
  S->>S: guardrails: diet, allergens, city, open
  A->>S: preview_order
  S->>DB: store cnf_id, cart fingerprint, total, expiry 10 min
  S-->>A: bill + confirmation_id (+ requires_extra_confirmation above ₹2,000 or budget)
  Note over A: shows the bill, waits for the user's yes
  A->>S: place_order(confirmation_id [, confirmed_total])
  S->>DB: UPDATE … SET used_at WHERE id = … AND used_at IS NULL
  S->>S: cart still matches fingerprint? dishes still safe? restaurant open?
  S-->>A: order, or a typed error with a hint
```

`place_order` succeeds only if:
- the id belongs to this user, is unused and unexpired;
- the cart still matches what was previewed;
- every dish still passes the guardrails;
- above ₹2,000 or the budget, `confirmed_total` equals the exact total.

A prompt can be talked around; a database row can't (D-016, D-017).

### A Genie turn

1. `POST /api/genie/chat` checks the spend guard and the conversation, and stores the user's message. A refusal at this point is an ordinary JSON error.
2. The agent loop streams the model's reply. Each tool call runs through the MCP server in-process.
3. Before `place_order` runs, **`gate.py` checks the server-side history**:
   - a preview succeeded;
   - the user has written since;
   - their latest message is a plain yes;
   - the call names that preview's confirmation id.
   "Yes but add a coke" is not a yes (D-019).
4. Every model reply and its tool results are stored in one commit, so a conversation can always be resumed. The history comes from the server, never the client, so a client can't forge a "yes".
5. Events stream to the browser: `text`, `tool_call`, `tool_result`, `cart`, `error`, `done` (with time, tool and model calls, and cost).
6. Limits per turn: 8 tool calls, then the model must answer in text. No new model call starts after 30 s, which keeps the turn inside the host's 60 s.

### Live tracking (G3)

- `GET /api/orders/{id}/stream` sends the whole order now, then again on every status change, then `end`.
- It reads the order every 2 s. Each read opens and closes its own database session, and reading is what advances the simulator.
- It closes itself after about 50 s, because of the host's 60 s limit. The browser's `EventSource` reconnects within 3 s. Each message is the whole order, so nothing is lost across a reconnect (D-023).

## Security

- **Passwords:** Argon2.
- **Tokens:**
  - stored as SHA-256 hashes; shown once; the list shows the last 4 characters;
  - creating and revoking tokens needs the browser session, so a leaked token can't mint more (D-009, D-014).
- **Prompt injection:**
  - restaurant descriptions are never returned by any tool (D-015);
  - the address comes only from the profile;
  - open or closed comes only from data fields;
  - ordering always needs a confirmation id.
- **Safety rules can only be tightened** by Genie or by a token. Loosening needs the profile page (D-016).
- **MCP:**
  - a missing or bad token gets 401 before the request reaches MCP;
  - requests addressed to an unknown host get 421, as DNS-rebinding protection (D-018).
- **Rate limits are counted in the database:**
  - eval tokens: 60 per IP per hour, 1,000 per hour overall;
  - Genie: 30 messages per user per hour, 1,500 per day.
  An in-memory counter would reset with every serverless instance (D-012, D-019).
- **Logging:** logs carry a short hash of the user id, never an email, name or address.
- **Secrets:** they live only in git-ignored `.env` files and the Vercel dashboard.

## Trade-offs

| Chose | Over | Because | Cost |
|---|---|---|---|
| One FastAPI app for site, API and MCP | separate frontend and MCP services | one deploy, one domain, one service layer | the site is plain HTML/JS without a framework (D-021) |
| Vercel serverless | an always-on server (Render, Cloud Run) | no sleeping, so no long cold start for hidden tests | no background workers; 60 s function limit |
| Simulator computed on read | a worker or queue | works on serverless with no extra service | status only moves when someone looks; tracking must poll |
| Stateless MCP, JSON responses | session-based MCP | any instance can answer any request | the server can't push to MCP clients; they call `track_order` |
| SSE polling for live tracking | WebSockets or pub/sub | plain HTTP, one-way, auto-reconnect | a stream reopens every ~50 s; a read every 2 s per watcher |
| Guardrails and yes-check in code | rules in the prompt | the model can err or be talked around | a strict yes-check sometimes asks once more |
| Claude Haiku 5.5, effort low | a larger model | about one US cent per order conversation; the code carries the safety | weaker judgement, measured by the evals |
| Hours informational (`ENFORCE_HOURS=false`) | hard opening hours | hidden tests run at any hour | a user can order outside a restaurant's usual hours |
| Demo clock 10× faster (`SIM_SPEED`) | real time | a whole delivery fits in a demo | ETA and arrival time differ; the card shows both |
| Real Postgres in tests | mocks or SQLite | catches what only Postgres does (arrays, constraints, races) | tests need the Neon dev branch and take ~12 minutes |
| Fixed city areas | geocoding addresses | no paid API, no failure mode | users pick from a list of areas (D-008) |

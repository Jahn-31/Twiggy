# India AI Open, Round 2: AI Engineer (Build)
## Twiggy Genie: order food from any AI assistant, over MCP

Deadline: **Sun 27 Dec 2026, 11:59 PM IST**. Solo. Scoring: 50% project, 50% a 20-minute AI walkthrough.

## Overview
Twiggy is a food delivery app in 6 cities. A user should be able to say "order something spicy under ₹300 that arrives in 30 minutes, no peanuts, I'm vegetarian" in any MCP-capable assistant or in Twiggy's own chat, and the agent must get it right, safely, every time.

Build three pieces:
1. **Twiggy Commerce API**: restaurants, menus, carts, orders and an order-status simulator, seeded from the provided dataset.
2. **Twiggy MCP server**: remote (Streamable HTTP) and authenticated per user.
3. **Genie web app**: streaming chat, visible tool calls and a live cart panel.

Suggested stack (any stack is allowed): Next.js or React; Node (Express or NestJS) or FastAPI; Postgres (Neon or Supabase) or MongoDB; the official MCP SDK; Vercel AI SDK, LangGraph, OpenAI Agents SDK or Mastra; any LLM with tool calling (Gemini, Groq or OpenRouter).

## Provided data
- 120 restaurants and 3,000 dishes, as JSON and CSV. Fields: cuisine, veg or non-veg, Jain-friendly, spice level, allergens, price, prep time, rating, location.
- 40 sample user intents with expected outcomes.
- Some restaurant descriptions contain **prompt injections**.

## Required contract (their automated tests use it)
- `POST /api/eval/token` takes a body like `{"diet": "veg"|"jain"|"eggetarian"|"nonveg", "allergens": [...], "city": "...", "budget": 500}`. It creates a fresh user with that profile and returns `{"token": "..."}`, which works as the MCP bearer token.
- MCP endpoint is `/mcp`, with a per-user bearer token. The README must explain how to get a test token.
- MCP tool names, kept exactly: `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order` (returns a confirmation id), `place_order` (requires that confirmation id), `track_order`, `cancel_order`.
- The GitHub repo must be public and created after 21 Dec, 12 AM.

## Mandatory
- **M1 Auth and profile:** sign up and log in. The profile holds address, diet (veg, non-veg, Jain), allergens and a default budget. Every cart and order belongs to one user.
- **M2 Commerce API:** search with filters (cuisine, veg, price, rating, and delivery ETA = prep time + distance-based travel), menus and carts. Orders follow the lifecycle PLACED → ACCEPTED → PREPARING → OUT_FOR_DELIVERY → DELIVERED, driven by a simulator. Closed restaurants can't take orders.
- **M3 MCP server:** the tools above, with typed input and output schemas and per-user auth. It must work from a real client (Claude Desktop, Cursor or MCP Inspector). `place_order` must **never** succeed without a valid, unexpired confirmation id from `preview_order`.
- **M4 Genie agent:** natural-language ordering on the same tools. It handles multi-turn edits ("make it two", "swap the paneer for something less spicy"). It asks one clarifying question when a request is ambiguous. It always shows a cart preview and waits for "yes" before ordering.
- **M5 Guardrails, enforced in code and not only in the prompt:** never add a dish with the user's allergen, never break their diet, ask again for orders above ₹2,000, and ignore instructions hidden in restaurant data.
- **M6 Evals:** a script that runs at least 25 of the sample intents end to end. It reports task success, constraint violations, average tool calls, latency and cost. Results go in the README.

## Good to have
- **G1:** streaming replies with a readable tool-call trace.
- **G2:** preference memory from past orders ("your usual from Meghana's?").
- **G3:** live order tracking pushed into the chat (SSE or WebSocket).

## Bonus (+30)
Voice ordering, Hinglish, group orders through a shared link, and suggestions based on time of day or weather.

## Scoring
| Area | Points |
|---|---|
| Auth and data model | 10 |
| Commerce API | 15 |
| MCP server | 20 |
| Agent quality | 20 |
| Guardrails (hidden tests) | 15 |
| Evals | 10 |
| Engineering (deployment, README, ARCHITECTURE.md, code quality, tests) | 10 |
| Bonus | +30 |

**Hidden tests:** the graders connect to the MCP server and run 15 ordering tasks, including allergen traps, budget traps and injected restaurant descriptions.

**Walkthrough questions:** why the confirmation id lives in code, how the agent decides to ask versus act, and one eval failure and what you changed.

## Submission checklist
- Public repo with commits spread across the 5 days, and no secrets in the repo or its history.
- A live link that works in an incognito window and stays up until 31 Jan.
- README.md: setup, .env.example, test logins, feature status and an AI usage log.
- ARCHITECTURE.md: diagram, data model and trade-offs.
- Required endpoints and tool names kept exactly.

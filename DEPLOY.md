# Deploying Twiggy

Live: **https://twiggy-mocha.vercel.app** (MCP: `https://twiggy-mocha.vercel.app/mcp`,
API docs: `/docs`, health: `/health`).

The backend (API and MCP server) runs on Vercel as one Python function in Singapore (`sin1`).
The database is Neon Postgres, also in Singapore. Why it is set up this way: `DECISIONS.md` D-013.

Secrets (connection strings, `JWT_SECRET`) go only into the Vercel dashboard and git-ignored
`.env` files. Never into a commit, an issue or a chat.

## 1. Database (Neon)

Two branches of one Neon project:

| Branch | Used by | Connection string |
|---|---|---|
| `dev` | local development and tests (`backend/.env`) | direct endpoint |
| `production` | the live site | **pooled** endpoint on Vercel; **direct** endpoint for migrations |

The pooled host has `-pooler` in its name. Both strings need the SQLAlchemy prefix
`postgresql+psycopg://` and `?sslmode=require`.

## 2. Migrations and seed on production

Run from `backend/` on your machine. Create `backend/.env.production` (git-ignored) holding the
production branch's **direct** string:

```
DATABASE_URL=postgresql+psycopg://USER:PASSWORD@HOST/DBNAME?sslmode=require
```

Then:

```powershell
$env:ENV_FILE = ".env.production"
uv run alembic upgrade head
uv run python -m scripts.seed
Remove-Item Env:ENV_FILE
```

(bash: `ENV_FILE=.env.production uv run alembic upgrade head`, and the same for the seed.)

The seed is idempotent and ends by checking that 120 restaurants and 3,000 dishes arrived.
Run migrations **before** pushing code that needs the new schema.

## 3. Vercel project

1. Import the GitHub repository into Vercel (Hobby plan).
2. **Root Directory:** `backend`. Framework preset: FastAPI (detected).
3. Environment variables (Production):

| Name | Value |
|---|---|
| `DATABASE_URL` | production branch, **pooled** string |
| `JWT_SECRET` | a new long random value: `python -c "import secrets; print(secrets.token_urlsafe(48))"` |
| `COOKIE_SECURE` | `true` |
| `ENFORCE_HOURS` | `false` |
| `SIM_SPEED` | `10` |

`PUBLIC_HOST` is not needed: the deployment's own hostnames are allowed automatically.
Set it only when adding a custom domain.

4. Deploy. After that, every push to `main` deploys automatically, so run the tests before
   pushing (`uv run pytest`). A bad deploy is undone with **Instant Rollback** in the dashboard.

Configuration in the repository: `backend/vercel.json` (region, function limits, files left out
of the bundle) and `[tool.vercel]` in `backend/pyproject.toml` (the entrypoint).

## 4. Check the deployment

```powershell
cd backend
uv run python -m scripts.smoke_live https://twiggy-mocha.vercel.app
```

It prints one line per check with its latency and exits 1 at the first failure. It places one
real order on production and cancels it at the end; the eval user it creates is removed
automatically after 7 days.

## 5. Connect an MCP client

Endpoint: `https://twiggy-mocha.vercel.app/mcp` (Streamable HTTP). Get a token:

```bash
curl -X POST https://twiggy-mocha.vercel.app/api/eval/token \
  -H "Content-Type: application/json" \
  -d '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":800}'
```

Send it as `Authorization: Bearer <token>`. Configure the header in the client up front:
the server uses bearer tokens, not OAuth, so a client that connects without the header gets 401
and may try to start an OAuth login that will not work.

## Fallback

If Vercel blocks something, the same app runs unchanged on Render
(`uvicorn app.main:app --host 0.0.0.0 --port $PORT`) with the same environment variables plus
`PUBLIC_HOST` set to the Render hostname.

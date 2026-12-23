"""App settings, read from environment variables (or a local .env file).

Every setting has one place to live. Secrets (DATABASE_URL, JWT_SECRET) never go in code.
"""

import os
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

BACKEND_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BACKEND_DIR.parent

# Which env file to read, relative to backend/. Default .env (the Neon dev branch).
# Run production migrations with ENV_FILE=.env.production; on Vercel no file exists
# and every value comes from the project's environment variables.
ENV_FILE = BACKEND_DIR / os.environ.get("ENV_FILE", ".env")


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    # Postgres connection, SQLAlchemy format: postgresql+psycopg://user:pass@host/db?sslmode=require
    database_url: str = ""

    # Where the dataset JSON files live
    data_dir: Path = REPO_ROOT / "data"

    # Decision D-001: only is_open=false blocks orders. Opening hours are informational
    # unless this is switched on. Keep it OFF on the live site (graders test at any hour).
    enforce_hours: bool = False

    # Order simulator: cooking and travel run this many times faster than the real ETA,
    # so a 30-minute delivery completes in about 3 minutes. 1 = real time.
    sim_speed: float = 10.0

    # Public hostname of the live site (e.g. twiggy.vercel.app). The MCP endpoint only
    # accepts requests addressed to localhost or this host (DNS-rebinding protection).
    public_host: str = ""
    # Set automatically by Vercel (hostnames without https://). Added to the MCP allowed
    # hosts, so PUBLIC_HOST is only needed for a custom domain or another host.
    vercel_project_production_url: str = ""
    vercel_url: str = ""

    # Genie agent (D-019). The key is a secret: .env locally, Vercel env vars live.
    anthropic_api_key: str = ""
    genie_model: str = "claude-haiku-5-5"
    genie_effort: str = "low"           # thinking depth; low keeps chat replies fast
    # Spend guard (the site is public and the API key is billed): user messages, not LLM calls
    genie_user_hourly_limit: int = 30
    genie_daily_limit: int = 1500

    # All opening-hours logic uses Indian time, never the server's clock zone
    timezone: str = "Asia/Kolkata"

    # Signs login-session JWTs. Long random value, set per environment, never committed.
    # Generate one with: python -c "import secrets; print(secrets.token_urlsafe(48))"
    jwt_secret: str = ""
    session_ttl_hours: int = 24 * 7
    # Session cookie is sent only over HTTPS. Set false only for local http://localhost testing.
    cookie_secure: bool = True


settings = Settings()

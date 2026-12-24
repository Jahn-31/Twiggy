"""The website: plain HTML, CSS and JavaScript served by this same FastAPI app (D-021).

One origin for pages and API, so the httpOnly session cookie works without CORS,
and Vercel deploys one function. There is no build step: the files below are
served as they are.
"""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

WEB_DIR = Path(__file__).resolve().parent
PAGES_DIR = WEB_DIR / "pages"
STATIC_DIR = WEB_DIR / "static"

router = APIRouter(include_in_schema=False)
static_files = StaticFiles(directory=STATIC_DIR)

# URL path -> HTML file. Pages decide on the client whether the visitor is logged
# in (GET /api/me), so these routes stay simple and cacheable.
PAGES = {
    "/": "landing.html",
    "/login": "login.html",
    "/signup": "signup.html",
    "/profile": "profile.html",
    "/app": "app.html",
}


def _page(filename: str):
    def serve() -> FileResponse:
        return FileResponse(PAGES_DIR / filename, media_type="text/html")
    return serve


for path, filename in PAGES.items():
    router.add_api_route(path, _page(filename), methods=["GET"])

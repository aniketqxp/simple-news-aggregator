"""
Sample mode: the real UI and API over the invented RSS fixture, fully offline.

    python -m tools.sample_app      # http://127.0.0.1:8765

Parsing, dedup, the article cache and the /fetch-news route are the real code.
The transport, resolver and URL decoder are local fakes, so nothing leaves the
machine. Searching "slow" delays the response; "error" makes the feed fail; "flaky"
fails on every other attempt, so Retry succeeds.
The live app (main.py) does not import this module.
"""
import itertools
import re
import time
from contextlib import contextmanager
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, urlsplit

from bs4 import BeautifulSoup
from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles

from src.api.routes import router
from src.services import news_service, safe_fetch
from tools.replay import FIXTURE, offline_fakes

ROOT = Path(__file__).resolve().parent.parent
STYLES = Path(__file__).resolve().parent / "sample_assets" / "sample.css"
SLOW_SECONDS = 3
CSP = ("default-src 'self'; script-src 'self' 'unsafe-inline'; "
       "style-src 'self' 'unsafe-inline'; img-src 'self' data:")
BANNER = ('<div class="sample-banner" role="note"><strong>Sample mode</strong> · '
          'Invented publishers and stories. Every topic returns the same offline feed. '
          'Try “slow”, “error” or “flaky”.</div>')


def sample_page() -> str:
    """The real index.html with CDN tags removed and sample labels added."""
    html = (ROOT / "static" / "index.html").read_text(encoding="utf-8")
    html = re.sub(r"<link[^>]+fonts\.(googleapis|gstatic)\.com[^>]*>", "", html)
    html = re.sub(r'<script src="https://cdn\.tailwindcss\.com"></script>', "", html)
    html = re.sub(r"<script>\s*tailwind\.config.*?</script>", "", html, flags=re.S)
    html = html.replace("</head>", '<link rel="stylesheet" href="sample.css">\n</head>')
    html = re.sub(r"(<body[^>]*>)", r"\1\n" + BANNER, html)
    html = html.replace("Real-time extraction", "Synthetic sample data")
    return html.replace("Extracting articles…", "Loading sample stories…")


def _build(downloads) -> FastAPI:
    app = FastAPI(title="Feed (sample mode)")

    @app.middleware("http")
    async def same_origin_only(request, call_next):
        response = await call_next(request)
        response.headers["Content-Security-Policy"] = CSP
        return response

    app.include_router(router)

    @app.get("/")
    @app.get("/index.html")
    def index():
        return HTMLResponse(sample_page())

    @app.get("/sample.css")
    def styles():
        return FileResponse(STYLES)

    @app.get("/sample-metrics")
    def metrics():
        raw = len(BeautifulSoup(FIXTURE.read_bytes(), "xml").find_all("item"))
        return {"raw_items": raw, "article_downloads": len(downloads),
                "cached_articles": len(news_service.article_cache)}

    app.mount("/", StaticFiles(directory=ROOT / "static"), name="static")
    return app


@contextmanager
def sample_app():
    with offline_fakes() as downloads:
        fixture_get = safe_fetch.pinned_get

        flaky = itertools.count()

        def get(url, **kwargs):
            query = parse_qs(urlsplit(url).query).get("q", [""])[0].lower()
            if query == "error" or (query == "flaky" and next(flaky) % 2 == 0):
                raise safe_fetch.FetchError("sample upstream failure")
            if query == "slow":
                time.sleep(SLOW_SECONDS)
            return fixture_get(url, **kwargs)

        with mock.patch.object(safe_fetch, "pinned_get", side_effect=get):
            yield _build(downloads)


if __name__ == "__main__":
    import uvicorn

    with sample_app() as app:
        uvicorn.run(app, host="127.0.0.1", port=8765, log_level="warning")

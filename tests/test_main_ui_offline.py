"""Deterministic checks that the main app UI is self-contained with local assets only."""
import re
from pathlib import Path
from urllib.parse import urlsplit

from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from src.main import app

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "static"


def _is_external(url: str) -> bool:
    u = url.strip()
    return u.startswith(("http://", "https://", "//"))


def _local_path(url: str) -> str:
    return urlsplit(url).path.lstrip("/")


def test_main_index_has_no_external_runtime_assets():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")

    assert "cdn.tailwindcss.com" not in html
    assert "tailwind.config" not in html
    assert "fonts.googleapis.com" not in html
    assert "fonts.gstatic.com" not in html

    client = TestClient(app)
    for tag in soup.find_all(["script", "link", "img"]):
        url = tag.get("src") or tag.get("href")
        if not url or url.startswith("data:"):
            continue
        assert not _is_external(url), f"External runtime asset reference found: {tag}"
        rel_path = _local_path(url)
        assert (STATIC / rel_path).is_file(), f"Missing local asset: {rel_path}"
        resp = client.get(f"/{rel_path}")
        assert resp.status_code == 200, f"Failed to serve /{rel_path}: {resp.status_code}"


def test_local_css_has_no_external_fetches():
    for css_name in ("utilities.css", "styles.css"):
        css = (STATIC / "css" / css_name).read_text(encoding="utf-8")
        assert "@import" not in css, f"Unexpected @import in {css_name}"
        for match in re.findall(r"url\(([^)]+)\)", css):
            cleaned = match.strip().strip("\"'")
            assert not _is_external(cleaned), f"External url() in {css_name}: {cleaned}"
        assert "Inter" not in css, f"Unexpected unbundled font reference in {css_name}"


def test_all_html_and_js_classes_are_defined_locally():
    html = (STATIC / "index.html").read_text(encoding="utf-8")
    js = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
    css = (
        (STATIC / "css" / "utilities.css").read_text(encoding="utf-8")
        + "\n"
        + (STATIC / "css" / "styles.css").read_text(encoding="utf-8")
    )

    classes = set()
    for m in re.findall(r'class="([^"]+)"', html):
        classes.update(m.split())
    for m in re.findall(r'class="([^"]+)"', js):
        cleaned = re.sub(r"\$\{[^}]+\}", " ", m)
        classes.update(cleaned.split())
    for m in re.findall(r"className\s*=\s*(?:[^;]+)", js):
        for q in re.findall(r"'([^']+)'", m):
            classes.update(q.split())
    for m in re.findall(r"classList\.(?:add|remove|toggle)\(\s*'([^']+)'", js):
        classes.add(m)

    # Marker/JS-hook classes that intentionally have no standalone CSS declaration.
    ignored = {"dark", "dropdown-value"}
    missing = []
    for cls in sorted(classes - ignored):
        escaped = re.sub(r"([:/.\[\]])", r"\\\1", cls)
        pattern = r"\." + re.escape(escaped) + r"(?![a-zA-Z0-9_-])"
        if not re.search(pattern, css):
            missing.append(cls)

    assert not missing, f"Classes missing from local CSS: {missing}"


def test_main_ui_served_by_app_matches_static_file():
    client = TestClient(app)
    resp = client.get("/")
    assert resp.status_code == 200
    assert resp.content == (STATIC / "index.html").read_bytes()
    assert "css/utilities.css" in resp.text
    assert "css/styles.css" in resp.text

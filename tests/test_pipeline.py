import threading
from pathlib import Path
from unittest import mock

import pytest
from fastapi.testclient import TestClient

from tools import replay
from src.core.config import LOCAL_LOGO
from src.main import app
from src.services import news_service as ns

client = TestClient(app)


@pytest.fixture(autouse=True)
def clean_cache():
    ns.article_cache.clear()
    yield
    ns.article_cache.clear()


@pytest.fixture
def fakes():
    with replay.offline_fakes() as downloads:
        yield downloads


def test_url_normalization():
    base = ns.normalize_url("https://News.Example:443/a/?b=2&a=1&utm_source=x&fbclid=y#top")
    assert base == ns.normalize_url("https://news.example/a?a=1&b=2")
    assert base != ns.normalize_url("https://news.example/a?a=1&b=3")
    assert ns.normalize_url("javascript:alert(1)") == ""


def test_title_normalization():
    a = ns.normalize_title("Solar Ferry: Pilot! - Sample Wire", "Sample Wire")
    assert a == ns.normalize_title("solar ferry pilot - Example Ledger", "Example Ledger")
    # A suffix that is not the item's own publisher is part of the headline
    assert ns.normalize_title("Ferry - Phase 2", "Sample Wire") == "ferry phase 2"


def test_dedup_runs_before_limit_and_keeps_order(fakes):
    results = ns.fetch_news_results("q", limit=5)
    assert [r["source"] for r in results] == [
        "Example Ledger", "Fixture Times", "Mock Gazette", "Example Ledger", "Sample Wire",
    ]
    assert len({r["link"] for r in results}) == 5


def test_merged_stories_keep_attribution(fakes):
    ferry, library = ns.fetch_news_results("q", limit=5)[:2]
    assert ferry["link"] == "https://ledger.example/ferry"
    assert [o["source"] for o in ferry["also_reported_by"]] == ["Example Ledger", "Sample Wire"]
    assert ferry["also_reported_by"][1]["link"] == "https://wire.example/ferry"
    assert all(o["pubDate"] for o in ferry["also_reported_by"])
    # Two redirect links resolving to one publisher URL collapse after decoding
    assert library["link"] == "https://times.example/library"
    assert len(library["also_reported_by"]) == 1


def test_results_carry_no_remote_image_urls(fakes):
    for r in ns.fetch_news_results("q"):
        assert r["logo"] == LOCAL_LOGO
        assert r["thumbnail"] == ""


def test_image_proxy_is_gone():
    with mock.patch("requests.get") as get:
        response = client.get("/proxy-image", params={"url": "aHR0cDovLzEyNy4wLjAuMS8"})
    assert response.status_code == 404
    get.assert_not_called()


def test_unsafe_links_are_neutralised():
    entry = {"title": "t", "link": ns.safe_link("javascript:alert(1)"), "source": "s",
             "pubDate": "", "also_reported_by": []}
    with mock.patch.object(ns, "Article") as article:
        assert ns.process_news_item(entry)["link"] == "#"
    article.assert_not_called()


def test_extraction_is_bounded():
    with mock.patch.object(ns, "Article") as article:
        article.return_value.text = "body"
        ns.fetch_and_parse_article("https://a.example/x")
    kwargs = article.call_args.kwargs
    assert kwargs["timeout"] == ns.REQUEST_TIMEOUT
    assert kwargs["fetch_images"] is False
    assert kwargs["follow_meta_refresh"] is False
    assert kwargs["allow_binary_content"] is False


def test_real_newspaper_config_accepts_bounds():
    article = ns.Article("https://a.example/x", timeout=10, fetch_images=False,
                         allow_binary_content=False)
    assert article.config.requests_params["timeout"] == 10
    assert article.config.fetch_images is False


@pytest.mark.parametrize("failure", ["raises", "empty"])
def test_failed_extraction_is_not_cached(failure):
    with mock.patch.object(ns, "Article") as article:
        article.return_value.text = ""
        if failure == "raises":
            article.return_value.parse.side_effect = RuntimeError("boom")
        ns.fetch_and_parse_article("https://a.example/x")
        ns.fetch_and_parse_article("https://a.example/x")
    assert article.call_count == 2
    assert not ns.article_cache


def test_successful_extraction_is_cached_until_expiry():
    with mock.patch.object(ns, "Article") as article, mock.patch.object(ns.time, "time") as now:
        article.return_value.text = "body"
        now.return_value = 1000.0
        ns.fetch_and_parse_article("https://a.example/x")
        ns.fetch_and_parse_article("https://a.example/x")
        assert article.call_count == 1
        now.return_value = 1000.0 + ns.CACHE_EXPIRY_SECONDS
        ns.fetch_and_parse_article("https://a.example/x")
    assert article.call_count == 2


def test_cache_survives_concurrent_eviction(monkeypatch):
    monkeypatch.setattr(ns, "MAX_CACHE_ENTRIES", 3)
    errors = []

    def hammer(n):
        try:
            for i in range(2000):
                ns._cache_put(f"k{(i + n) % 7}", {"snippet": "s"})
                ns._cache_get(f"k{i % 7}")
        except Exception as e:  # pragma: no cover - only on a race
            errors.append(e)

    threads = [threading.Thread(target=hammer, args=(n,)) for n in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors
    assert len(ns.article_cache) <= 3


def test_api_returns_attribution(fakes):
    body = client.get("/fetch-news", params={"q": "synthetic"}).json()
    assert body[0]["also_reported_by"][1]["source"] == "Sample Wire"


def test_query_length_is_capped():
    assert client.get("/fetch-news", params={"q": "x" * 201}).status_code == 422


def test_committed_replay_matches_pipeline():
    committed = Path(replay.OUTPUT).read_text(encoding="utf-8")
    assert committed == replay.render(replay.build()), "run: python -m tools.replay"

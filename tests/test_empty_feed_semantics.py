"""Deterministic tests for empty RSS, malformed upstream, query normalization, and waiter timeout."""
import concurrent.futures
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from src.main import app
from src.services import news_service as ns

EMPTY_RSS = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<rss version="2.0"><channel><title>Empty feed</title></channel></rss>'
)
SINGLE_ITEM_RSS = (
    b'<?xml version="1.0" encoding="UTF-8"?>'
    b'<rss version="2.0"><channel><title>Synthetic feed</title>'
    b'<item><title>Controlled story - Test Source</title>'
    b'<link>https://news.google.com/articles/test</link>'
    b'<pubDate>Mon, 05 Jan 2026 08:00:00 GMT</pubDate>'
    b'<description>RSS summary</description>'
    b'<source>Test Source</source></item></channel></rss>'
)


def _wait_for(predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out waiting for concurrent test state")


def _disable_enrichment(monkeypatch):
    monkeypatch.setattr(ns, "ENABLE_GNEWS_DECODER", False)
    monkeypatch.setattr(ns, "ENABLE_PUBLISHER_FETCH", False)


def test_valid_empty_rss_returns_200_empty_list(monkeypatch):
    _disable_enrichment(monkeypatch)
    monkeypatch.setattr(ns, "bounded_get", lambda *a, **kw: SimpleNamespace(content=EMPTY_RSS))

    with TestClient(app) as client:
        response = client.get("/fetch-news", params={"q": "no matching topic"})

    assert response.status_code == 200
    assert response.json() == []
    assert "Retry-After" not in response.headers
    assert not ns._inflight


@pytest.mark.parametrize(
    "payload",
    [
        b"",
        b"   \n\t  ",
        b"<html><body>503 Service Unavailable</body></html>",
        b"<rss><channel><item><title>broken",
        b"<rss version='2.0'></rss>",
        b"<feed><entry><title>not rss</title></entry></feed>",
    ],
)
def test_malformed_or_non_rss_upstream_returns_502(monkeypatch, payload):
    _disable_enrichment(monkeypatch)
    monkeypatch.setattr(ns, "bounded_get", lambda *a, **kw: SimpleNamespace(content=payload))

    with TestClient(app) as client:
        response = client.get("/fetch-news", params={"q": "malformed"})

    assert response.status_code == 502
    assert "Retry-After" not in response.headers
    assert not ns._inflight


def test_upstream_fetch_error_returns_502_and_recovers(monkeypatch):
    _disable_enrichment(monkeypatch)
    failing = True

    def upstream(*args, **kwargs):
        if failing:
            raise ns.FetchError("synthetic upstream failure")
        return SimpleNamespace(content=SINGLE_ITEM_RSS)

    monkeypatch.setattr(ns, "bounded_get", upstream)

    with TestClient(app) as client:
        bad = client.get("/fetch-news", params={"q": "upstream-err"})
        assert bad.status_code == 502
        assert "Retry-After" not in bad.headers
        assert not ns._inflight

        failing = False
        good = client.get("/fetch-news", params={"q": "upstream-err"})
        assert good.status_code == 200
        assert len(good.json()) == 1
    assert not ns._inflight


@pytest.mark.parametrize("query", ["", "   ", "\t\n  "])
def test_blank_and_whitespace_query_rejected_before_upstream(monkeypatch, query):
    _disable_enrichment(monkeypatch)
    calls = 0

    def upstream(*args, **kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(content=SINGLE_ITEM_RSS)

    monkeypatch.setattr(ns, "bounded_get", upstream)

    with TestClient(app) as client:
        response = client.get("/fetch-news", params={"q": query})

    assert response.status_code == 422
    assert calls == 0
    assert not ns._inflight


def test_fetch_news_results_rejects_blank_query_directly(monkeypatch):
    _disable_enrichment(monkeypatch)
    calls = 0

    def upstream(*args, **kwargs):
        nonlocal calls
        calls += 1
        return SimpleNamespace(content=SINGLE_ITEM_RSS)

    monkeypatch.setattr(ns, "bounded_get", upstream)

    with pytest.raises(ValueError):
        ns.fetch_news_results("   \t ")

    assert calls == 0
    assert not ns._inflight


def test_query_whitespace_normalization_coalesces_concurrent_requests(monkeypatch):
    _disable_enrichment(monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    seen_urls = []
    lock = threading.Lock()

    def upstream(url, **kwargs):
        with lock:
            seen_urls.append(url)
        entered.set()
        assert release.wait(5), "test failed to release upstream"
        return SimpleNamespace(content=SINGLE_ITEM_RSS)

    monkeypatch.setattr(ns, "bounded_get", upstream)
    try:
        with TestClient(app) as client, concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            f1 = pool.submit(client.get, "/fetch-news", params={"q": "  AI   news  "})
            assert entered.wait(5)
            f2 = pool.submit(client.get, "/fetch-news", params={"q": "AI news"})
            _wait_for(lambda: ns._request_slots._value == 18)
            release.set()
            r1 = f1.result(timeout=5)
            r2 = f2.result(timeout=5)
    finally:
        release.set()

    assert r1.status_code == 200
    assert r2.status_code == 200
    assert r1.json() == r2.json()
    assert len(seen_urls) == 1
    assert "q=AI%20news&" in seen_urls[0]
    assert not ns._inflight


def test_concurrent_valid_empty_rss_coalesces_and_returns_200(monkeypatch):
    _disable_enrichment(monkeypatch)
    entered = threading.Event()
    release = threading.Event()
    calls = 0
    lock = threading.Lock()

    def upstream(*args, **kwargs):
        nonlocal calls
        with lock:
            calls += 1
        entered.set()
        assert release.wait(5), "test failed to release upstream"
        return SimpleNamespace(content=EMPTY_RSS)

    monkeypatch.setattr(ns, "bounded_get", upstream)
    try:
        with TestClient(app) as client, concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            futures = [pool.submit(client.get, "/fetch-news", params={"q": "quiet"}) for _ in range(4)]
            assert entered.wait(5)
            _wait_for(lambda: ns._request_slots._value == 16)
            release.set()
            responses = [f.result(timeout=5) for f in futures]
    finally:
        release.set()

    assert calls == 1
    assert all(r.status_code == 200 and r.json() == [] for r in responses)
    assert not ns._inflight


def test_admitted_follower_wait_timeout_returns_503_with_retry_after(monkeypatch):
    _disable_enrichment(monkeypatch)
    monkeypatch.setattr(ns, "FEED_FETCH_DEADLINE_SECONDS", 0.05)
    entered = threading.Event()
    release = threading.Event()

    def upstream(*args, **kwargs):
        entered.set()
        assert release.wait(5), "test failed to release upstream"
        return SimpleNamespace(content=SINGLE_ITEM_RSS)

    monkeypatch.setattr(ns, "bounded_get", upstream)
    try:
        with TestClient(app) as client, concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
            owner = pool.submit(client.get, "/fetch-news", params={"q": "slow-topic"})
            assert entered.wait(5)
            follower = pool.submit(client.get, "/fetch-news", params={"q": "slow-topic"})
            follower_resp = follower.result(timeout=5)
            assert follower_resp.status_code == 503
            assert follower_resp.headers["Retry-After"] == "5"
            assert not owner.done()

            release.set()
            owner_resp = owner.result(timeout=5)
            # Owner also exceeded the shortened 50ms feed_deadline before processing items.
            assert owner_resp.status_code == 503
            assert owner_resp.headers["Retry-After"] == "5"
    finally:
        release.set()

    assert not ns._inflight
    assert ns._request_slots._value == 20
    assert ns._fetch_slots._value == 5

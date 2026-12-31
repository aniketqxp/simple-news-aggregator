"""Concurrent requests through the ASGI API with a synthetic RSS upstream."""
import concurrent.futures
import threading
import time
from types import SimpleNamespace

from fastapi.testclient import TestClient

from src.main import app
from src.services import news_service as ns

RSS = b"""<rss><channel><item><title>Controlled story</title>
<link>https://news.google.com/articles/test</link><description>RSS summary</description>
<source>Test source</source></item></channel></rss>"""


def _wait_for(predicate, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return
        time.sleep(0.01)
    raise AssertionError("Timed out waiting for concurrent test state")


def _get(client, query):
    return client.get("/fetch-news", params={"q": query})


def test_distinct_requests_bound_upstream_and_recover(monkeypatch):
    """Twelve distinct requests admit five upstream calls; seven fail closed."""
    release = threading.Event()
    lock = threading.Lock()
    active = peak = calls = 0

    def upstream(url, **kwargs):
        nonlocal active, peak, calls
        with lock:
            calls += 1
            active += 1
            peak = max(peak, active)
        try:
            assert release.wait(5), "test failed to release upstream"
            return SimpleNamespace(content=RSS)
        finally:
            with lock:
                active -= 1

    monkeypatch.setattr(ns, "ENABLE_GNEWS_DECODER", False)
    monkeypatch.setattr(ns, "ENABLE_PUBLISHER_FETCH", False)
    monkeypatch.setattr(ns, "bounded_get", upstream)
    try:
        with TestClient(app) as client, concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            futures = [pool.submit(_get, client, f"distinct-{i}") for i in range(12)]
            _wait_for(lambda: sum(f.done() for f in futures) == 7)
            assert calls == peak == 5
            assert all(f.result().status_code == 503 and f.result().headers["Retry-After"] == "5"
                       for f in futures if f.done())
            release.set()
            responses = [f.result(timeout=5) for f in futures]
            assert sorted(r.status_code for r in responses) == [200] * 5 + [503] * 7
            assert _get(client, "recovery").status_code == 200
    finally:
        release.set()
    assert not ns._inflight


def test_identical_requests_share_failure_and_allow_recovery(monkeypatch):
    """Identical requests share the failure and a later call can succeed."""
    entered = threading.Event()
    release = threading.Event()
    calls = 0
    lock = threading.Lock()
    failing = True

    def upstream(url, **kwargs):
        nonlocal calls
        with lock:
            calls += 1
        entered.set()
        assert release.wait(5), "test failed to release upstream"
        if failing:
            raise ns.FetchError("synthetic failure")
        return SimpleNamespace(content=RSS)

    monkeypatch.setattr(ns, "ENABLE_GNEWS_DECODER", False)
    monkeypatch.setattr(ns, "ENABLE_PUBLISHER_FETCH", False)
    monkeypatch.setattr(ns, "bounded_get", upstream)
    try:
        with TestClient(app) as client, concurrent.futures.ThreadPoolExecutor(max_workers=12) as pool:
            futures = [pool.submit(_get, client, "same") for _ in range(12)]
            assert entered.wait(5)
            # Wait until all calls have entered their request handlers before releasing.
            _wait_for(lambda: ns._request_slots._value == 8)
            assert calls == 1
            release.set()
            responses = [f.result(timeout=5) for f in futures]
            assert [r.status_code for r in responses] == [502] * 12
            assert all("Retry-After" not in r.headers for r in responses)
            assert calls == 1
            assert not ns._inflight
            failing = False
            assert _get(client, "same").status_code == 200
            assert calls == 2
    finally:
        release.set()
    assert not ns._inflight


def test_identical_follower_admission_is_bounded(monkeypatch):
    """Twenty admitted callers share one owner; three extra callers fail closed."""
    entered = threading.Event()
    release = threading.Event()
    calls = 0
    lock = threading.Lock()

    def upstream(url, **kwargs):
        nonlocal calls
        with lock:
            calls += 1
        entered.set()
        assert release.wait(10), "test failed to release upstream"
        return SimpleNamespace(content=RSS)

    monkeypatch.setattr(ns, "ENABLE_GNEWS_DECODER", False)
    monkeypatch.setattr(ns, "ENABLE_PUBLISHER_FETCH", False)
    monkeypatch.setattr(ns, "bounded_get", upstream)
    try:
        with TestClient(app) as client, concurrent.futures.ThreadPoolExecutor(max_workers=23) as pool:
            futures = [pool.submit(_get, client, "shared") for _ in range(23)]
            assert entered.wait(5)
            _wait_for(lambda: sum(f.done() for f in futures) == 3)
            assert calls == 1
            assert all(f.result().status_code == 503 and f.result().headers["Retry-After"] == "5"
                       for f in futures if f.done())
            release.set()
            responses = [f.result(timeout=5) for f in futures]
            assert sorted(r.status_code for r in responses) == [200] * 20 + [503] * 3
            assert calls == 1
    finally:
        release.set()
    assert not ns._inflight


def test_unexpected_processing_exception_cleans_up(monkeypatch):
    """An exception after RSS retrieval releases capacity and the in-flight key."""
    monkeypatch.setattr(ns, "ENABLE_GNEWS_DECODER", False)
    monkeypatch.setattr(ns, "ENABLE_PUBLISHER_FETCH", False)
    monkeypatch.setattr(ns, "bounded_get", lambda *args, **kwargs: SimpleNamespace(content=RSS))
    original = ns.parse_rss_item

    def broken(item):
        raise RuntimeError("synthetic processing failure")

    monkeypatch.setattr(ns, "parse_rss_item", broken)
    with TestClient(app, raise_server_exceptions=False) as client:
        assert _get(client, "exception").status_code == 500
        assert not ns._inflight
        monkeypatch.setattr(ns, "parse_rss_item", original)
        assert _get(client, "exception").status_code == 200
    assert not ns._inflight

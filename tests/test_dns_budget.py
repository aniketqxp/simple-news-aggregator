"""Controlled resolver deadline and capacity tests; no network traffic."""
import threading
import time

import pytest

from src.services import safe_fetch as sf

PUBLIC = "93.184.216.34"


class Response:
    def __init__(self, status=200, headers=None):
        self.status_code = status
        self.headers = headers or {}
        self.closed = False

    def iter_content(self, chunk_size=16384):
        yield b"ok"

    def close(self):
        self.closed = True


def no_send(*args, **kwargs):
    pytest.fail("transport must not be called")


def test_stalled_resolver_returns_at_deadline_and_never_sends():
    release = threading.Event()
    finished = threading.Event()

    def resolver(host, port):
        try:
            release.wait()
            return (PUBLIC,)
        finally:
            finished.set()

    started = time.monotonic()
    try:
        with pytest.raises(sf.FetchTimeoutError):
            sf.bounded_get("https://publisher.example/", resolver=resolver,
                           transport=no_send, deadline_seconds=0.08)
        elapsed = time.monotonic() - started
        assert 0.06 <= elapsed < 0.8
    finally:
        release.set()
        assert finished.wait(1)


def test_default_getaddrinfo_stall_is_bounded(monkeypatch):
    release = threading.Event()
    entered = threading.Event()
    finished = threading.Event()

    def getaddrinfo(*args, **kwargs):
        entered.set()
        try:
            release.wait()
            return [(sf.socket.AF_INET, sf.socket.SOCK_STREAM, 0, "", (PUBLIC, 443))]
        finally:
            finished.set()

    monkeypatch.setattr(sf.socket, "getaddrinfo", getaddrinfo)
    try:
        started = time.monotonic()
        with pytest.raises(sf.FetchTimeoutError):
            sf.bounded_get("https://publisher.example/", transport=no_send,
                           deadline_seconds=0.08)
        assert entered.is_set()
        assert time.monotonic() - started < 0.8
    finally:
        release.set()
        assert finished.wait(1)


def test_resolver_error_propagates_and_capacity_recovers(monkeypatch):
    slots = threading.BoundedSemaphore(1)
    monkeypatch.setattr(sf, "_RESOLVER_SLOTS", slots)

    def fail(host, port):
        raise sf.UnsafeURLError("fake DNS failure")

    with pytest.raises(sf.UnsafeURLError, match="fake DNS failure"):
        sf.bounded_get("https://publisher.example/", resolver=fail,
                       transport=no_send, deadline_seconds=1)
    assert slots.acquire(blocking=False)
    slots.release()


def test_stalled_work_has_fixed_capacity_and_recovers(monkeypatch):
    slots = threading.BoundedSemaphore(2)
    monkeypatch.setattr(sf, "_RESOLVER_SLOTS", slots)
    release = threading.Event()
    lock = threading.Lock()
    calls = []

    def stalled(host, port):
        with lock:
            calls.append(host)
        release.wait()
        return (PUBLIC,)

    try:
        for _ in range(2):
            with pytest.raises(sf.FetchTimeoutError):
                sf.bounded_get("https://publisher.example/", resolver=stalled,
                               transport=no_send, deadline_seconds=0.05)
        started = time.monotonic()
        with pytest.raises(sf.FetchError, match="[Cc]apacity"):
            sf.bounded_get("https://publisher.example/", resolver=stalled,
                           transport=no_send, deadline_seconds=1)
        assert time.monotonic() - started < 0.5
        assert len(calls) == 2
    finally:
        release.set()
        # Ensure both worker slots are released before restoring the semaphore.
        assert slots.acquire(timeout=1)
        assert slots.acquire(timeout=1)
        slots.release()
        slots.release()

    result = sf.bounded_get("https://publisher.example/", resolver=lambda h, p: (PUBLIC,),
                            transport=lambda u, **kw: Response(), deadline_seconds=1)
    assert result.content == b"ok"


def test_redirect_resolution_uses_original_deadline_and_closes_response():
    release = threading.Event()
    finished = threading.Event()
    redirect = Response(302, {"Location": "https://second.example/"})
    sent = []

    def resolver(host, port):
        if host == "second.example":
            try:
                release.wait()
            finally:
                finished.set()
        return (PUBLIC,)

    def send(url, **kwargs):
        sent.append((url, kwargs["addresses"]))
        return redirect

    try:
        started = time.monotonic()
        with pytest.raises(sf.FetchTimeoutError):
            sf.bounded_get("https://first.example/", resolver=resolver,
                           transport=send, deadline_seconds=0.08)
        assert time.monotonic() - started < 0.8
        assert sent == [("https://first.example/", (PUBLIC,))]
        assert redirect.closed
    finally:
        release.set()
        assert finished.wait(1)


def test_mixed_public_private_answer_rejected_before_transport():
    with pytest.raises(sf.UnsafeURLError):
        sf.bounded_get("https://publisher.example/", resolver=lambda h, p: (PUBLIC, "10.0.0.1"),
                       transport=no_send, deadline_seconds=1)


def test_lazy_resolver_iteration_is_also_bounded():
    release = threading.Event()
    finished = threading.Event()

    def resolver(host, port):
        def answers():
            try:
                release.wait()
                yield PUBLIC
            finally:
                finished.set()
        return answers()

    try:
        with pytest.raises(sf.FetchTimeoutError):
            sf.bounded_get("https://publisher.example/", resolver=resolver,
                           transport=no_send, deadline_seconds=0.05)
    finally:
        release.set()
        assert finished.wait(1)

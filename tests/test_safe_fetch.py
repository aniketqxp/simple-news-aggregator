from unittest import mock

import pytest
import requests

from src.services import news_service as ns
from src.services import safe_fetch as sf

PUBLIC_IP = ("93.184.216.34",)


class FakeResponse:
    def __init__(self, status_code=200, headers=None, chunks=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._chunks = list(chunks) if chunks is not None else []
        self.closed = False
        self.chunks_yielded = 0

    def iter_content(self, chunk_size=16384):
        for chunk in self._chunks:
            self.chunks_yielded += 1
            yield chunk

    def close(self):
        self.closed = True


def _public_resolver(hostname, port):
    return PUBLIC_IP


def test_bounded_get_normal_streams_and_closes():
    resp = FakeResponse(
        status_code=200,
        headers={"Content-Type": "text/html; charset=utf-8", "Content-Length": "11"},
        chunks=[b"hello ", b"world"],
    )
    calls = []

    def getter(url, **kwargs):
        calls.append((url, kwargs))
        return resp

    result = sf.bounded_get(
        "https://publisher.example/story",
        max_bytes=64,
        deadline_seconds=5.0,
        allowed_content_types=("text/html",),
        requests_get=getter,
        resolver=_public_resolver,
    )
    assert result.status_code == 200
    assert result.content == b"hello world"
    assert result.redirects == 0
    assert resp.closed is True
    assert calls[0][1]["stream"] is True
    assert calls[0][1]["allow_redirects"] is False


def test_bounded_get_follows_valid_redirect_chain():
    r1 = FakeResponse(302, headers={"Location": "https://other.example/article"})
    r2 = FakeResponse(200, headers={"Content-Type": "text/html"}, chunks=[b"<p>ok</p>"])
    seq = iter([r1, r2])
    seen_urls = []

    def getter(url, **kwargs):
        seen_urls.append(url)
        return next(seq)

    result = sf.bounded_get(
        "https://start.example/r",
        max_redirects=2,
        requests_get=getter,
        resolver=_public_resolver,
    )
    assert result.url == "https://other.example/article"
    assert result.redirects == 1
    assert result.content == b"<p>ok</p>"
    assert seen_urls == ["https://start.example/r", "https://other.example/article"]
    assert r1.closed and r2.closed


@pytest.mark.parametrize(
    "bad_ip",
    [
        "127.0.0.1",
        "::1",
        "10.0.0.1",
        "172.16.0.1",
        "192.168.1.1",
        "169.254.169.254",
        "100.64.0.1",
        "::ffff:127.0.0.1",
        "::ffff:169.254.169.254",
        "0.0.0.0",
    ],
)
def test_validate_public_url_rejects_non_public_ips(bad_ip):
    with pytest.raises(sf.UnsafeURLError):
        sf.validate_public_url(
            "https://internal.example/secret",
            resolver=lambda h, p: (bad_ip,),
        )


def test_validate_public_url_rejects_mixed_public_and_private_dns():
    with pytest.raises(sf.UnsafeURLError):
        sf.validate_public_url(
            "https://dual.example/",
            resolver=lambda h, p: ("93.184.216.34", "10.0.0.5"),
        )


def test_validate_public_url_rejects_empty_and_failed_dns():
    with pytest.raises(sf.UnsafeURLError):
        sf.validate_public_url("https://empty.example/", resolver=lambda h, p: ())

    def boom(h, p):
        raise sf.UnsafeURLError("DNS failure")

    with pytest.raises(sf.UnsafeURLError):
        sf.validate_public_url("https://fail.example/", resolver=boom)


@pytest.mark.parametrize(
    "bad_url",
    [
        "",
        "   ",
        "ftp://example.com/file",
        "file:///etc/passwd",
        "javascript:alert(1)",
        "https://user:pass@example.com/",
        "https://example.com:8080/path",
        "https://example.com/a\r\nb",
        "https:///no-host",
    ],
)
def test_validate_public_url_negative_cases(bad_url):
    with pytest.raises(sf.UnsafeURLError):
        sf.validate_public_url(bad_url, resolver=_public_resolver)


def test_validate_public_url_enforces_exact_host_allowlist():
    with pytest.raises(sf.UnsafeURLError):
        sf.validate_public_url(
            "https://news.google.com.evil.example/rss",
            allowed_schemes=("https",),
            allowed_hosts=("news.google.com",),
            resolver=_public_resolver,
        )


def test_redirect_to_private_address_is_refused_before_second_request():
    r1 = FakeResponse(302, headers={"Location": "http://127.0.0.1/admin"})
    calls = []

    def getter(url, **kwargs):
        calls.append(url)
        return r1

    with pytest.raises(sf.UnsafeURLError):
        sf.bounded_get(
            "https://public.example/start",
            requests_get=getter,
            resolver=_public_resolver,
        )
    assert calls == ["https://public.example/start"]
    assert r1.closed is True


def test_redirect_to_disallowed_host_or_scheme_refused():
    r1 = FakeResponse(301, headers={"Location": "https://other.example/rss"})
    with pytest.raises(sf.UnsafeURLError):
        sf.bounded_get(
            "https://news.google.com/rss/search?q=test",
            allowed_schemes=("https",),
            allowed_hosts=("news.google.com",),
            requests_get=lambda u, **kw: r1,
            resolver=_public_resolver,
        )

    r2 = FakeResponse(302, headers={"Location": "http://news.google.com/rss"})
    with pytest.raises(sf.UnsafeURLError):
        sf.bounded_get(
            "https://news.google.com/rss/search?q=test",
            allowed_schemes=("https",),
            allowed_hosts=("news.google.com",),
            requests_get=lambda u, **kw: r2,
            resolver=_public_resolver,
        )


def test_redirect_missing_location_and_too_many_redirects():
    r_missing = FakeResponse(302, headers={})
    with pytest.raises(sf.UnsafeURLError):
        sf.bounded_get(
            "https://public.example/a",
            requests_get=lambda u, **kw: r_missing,
            resolver=_public_resolver,
        )

    r_loop = FakeResponse(302, headers={"Location": "https://public.example/loop"})
    with pytest.raises(sf.UnsafeURLError):
        sf.bounded_get(
            "https://public.example/loop",
            max_redirects=2,
            requests_get=lambda u, **kw: r_loop,
            resolver=_public_resolver,
        )


def test_oversize_declared_content_length_fails_before_streaming():
    resp = FakeResponse(
        200,
        headers={"Content-Length": "1000"},
        chunks=[b"x" * 1000],
    )
    with pytest.raises(sf.ResponseTooLargeError):
        sf.bounded_get(
            "https://public.example/big",
            max_bytes=100,
            requests_get=lambda u, **kw: resp,
            resolver=_public_resolver,
        )
    assert resp.chunks_yielded == 0
    assert resp.closed is True


def test_oversize_streaming_body_stops_early():
    resp = FakeResponse(
        200,
        headers={"Content-Type": "text/html"},
        chunks=[b"a" * 40, b"b" * 40, b"c" * 40, b"d" * 40],
    )
    with pytest.raises(sf.ResponseTooLargeError):
        sf.bounded_get(
            "https://public.example/stream",
            max_bytes=100,
            requests_get=lambda u, **kw: resp,
            resolver=_public_resolver,
        )
    assert resp.chunks_yielded == 3  # stopped before reading 4th chunk
    assert resp.closed is True


def test_timeout_while_streaming_and_exhausted_deadline():
    with pytest.raises(sf.FetchTimeoutError):
        sf.bounded_get(
            "https://public.example/a",
            deadline_seconds=0,
            requests_get=lambda u, **kw: pytest.fail("must not call getter"),
            resolver=_public_resolver,
        )

    resp = FakeResponse(200, chunks=[b"part1", b"part2"])
    # Advance monotonic clock past deadline before first chunk is processed
    clock = iter([100.0, 100.1, 100.2, 106.0])
    with mock.patch.object(sf.time, "monotonic", side_effect=lambda: next(clock)):
        with pytest.raises(sf.FetchTimeoutError):
            sf.bounded_get(
                "https://public.example/slow",
                deadline_seconds=5.0,
                requests_get=lambda u, **kw: resp,
                resolver=_public_resolver,
            )
    assert resp.closed is True


def test_requests_timeout_and_http_errors():
    def timeout_getter(url, **kwargs):
        raise requests.exceptions.ConnectTimeout("timed out")

    with pytest.raises(sf.FetchTimeoutError):
        sf.bounded_get(
            "https://public.example/t",
            requests_get=timeout_getter,
            resolver=_public_resolver,
        )

    r_500 = FakeResponse(500, headers={}, chunks=[b"err"])
    with pytest.raises(sf.FetchHTTPError):
        sf.bounded_get(
            "https://public.example/e",
            requests_get=lambda u, **kw: r_500,
            resolver=_public_resolver,
        )

    r_bin = FakeResponse(200, headers={"Content-Type": "application/octet-stream"}, chunks=[b"\x00"])
    with pytest.raises(sf.FetchError):
        sf.bounded_get(
            "https://public.example/bin",
            allowed_content_types=("text/html",),
            requests_get=lambda u, **kw: r_bin,
            resolver=_public_resolver,
        )


def test_news_service_disables_decoder_and_publisher_fetch_by_default():
    entry = {
        "title": "Sample",
        "link": "https://news.google.com/rss/articles/SYNTHETIC",
        "pubDate": "",
        "source": "Wire",
        "logo": "",
        "thumbnail": "",
        "snippet": "Fallback snippet",
        "also_reported_by": [],
    }
    with mock.patch.object(ns, "ENABLE_GNEWS_DECODER", False), \
         mock.patch.object(ns, "ENABLE_PUBLISHER_FETCH", False), \
         mock.patch.object(ns, "gnewsdecoder") as dec, \
         mock.patch.object(ns.requests, "get") as get:
        out = ns.process_news_item(entry)
    assert out["link"] == entry["link"]
    assert out["snippet"] == "Fallback snippet"
    dec.assert_not_called()
    get.assert_not_called()


def test_news_service_rss_fetch_returns_empty_on_oversize_or_refused():
    oversize_resp = FakeResponse(
        200,
        headers={"Content-Type": "application/rss+xml", "Content-Length": str(ns.MAX_RSS_BYTES + 1)},
        chunks=[b"x"],
    )
    with mock.patch.object(sf, "resolve_host", return_value=PUBLIC_IP), \
         mock.patch.object(ns.requests, "get", return_value=oversize_resp):
        assert ns.fetch_news_results("synthetic") == []
    assert oversize_resp.closed is True

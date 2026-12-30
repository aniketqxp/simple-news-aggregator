"""Socket and TLS boundary tests for the pinned transport. No real network."""
import io
import socket
import ssl
from unittest import mock

import pytest

from src.services import safe_fetch as sf

FIRST, SECOND = "93.184.216.34", "93.184.216.35"


def _reply(body=b"ok", status=b"200 OK", headers=None):
    if headers is None:
        headers = [b"Content-Length: %d" % len(body)]
    return b"\r\n".join([b"HTTP/1.1 " + status, *headers, b"", body])


class Net:
    """Stands in for the socket and TLS layers and records what reaches them."""

    def __init__(self, *replies, refuse=(), tls_error=None):
        self.replies = list(replies)
        self.refuse = set(refuse)
        self.tls_error = tls_error
        self.connects, self.server_names, self.sockets = [], [], []

    def socket(self, family, kind):
        sock = FakeSocket(self, family)
        self.sockets.append(sock)
        return sock

    def wrap_socket(self, sock, server_hostname):
        self.server_names.append(server_hostname)
        if self.tls_error:
            raise self.tls_error
        return sock

    def __enter__(self):
        context = mock.Mock(wrap_socket=self.wrap_socket)
        self._patches = [
            mock.patch.object(sf.socket, "socket", self.socket),
            mock.patch.object(sf.ssl, "create_default_context", return_value=context),
        ]
        for patch in self._patches:
            patch.start()
        return self

    def __exit__(self, *exc):
        for patch in reversed(self._patches):
            patch.stop()


class FakeSocket:
    def __init__(self, net, family):
        self.net, self.family = net, family
        self.sent, self.timeouts, self.closed = b"", [], False

    def settimeout(self, value):
        self.timeouts.append(value)

    def connect(self, address):
        self.net.connects.append(address)
        if address[0] in self.net.refuse:
            raise ConnectionRefusedError("refused")

    def sendall(self, data):
        self.sent += data

    def makefile(self, mode, buffering=None):
        return io.BytesIO(self.net.replies.pop(0))

    def close(self):
        self.closed = True


def _get(url, addresses=(FIRST,), **kwargs):
    return sf.bounded_get(url, resolver=lambda h, p: addresses, **kwargs)


def test_connects_to_validated_ip_with_original_sni_and_host():
    with Net(_reply()) as net:
        result = _get("https://Publisher.example./a b?q=1#frag",
                      headers={"Host": "evil.example", "User-Agent": "t"})
    assert result.content == b"ok"
    assert net.connects == [(FIRST, 443)]
    assert net.server_names == ["publisher.example"]
    sent = net.sockets[0].sent
    assert sent.startswith(b"GET /a%20b?q=1 HTTP/1.1\r\n")
    assert b"\r\nHost: publisher.example\r\n" in sent
    assert b"evil.example" not in sent
    assert b"\r\nAccept-Encoding: identity\r\n" in sent
    assert net.sockets[0].closed
    assert all(0 < t <= 10 for t in net.sockets[0].timeouts)


def test_plain_http_skips_tls_and_nondefault_port_is_in_host():
    with Net(_reply(), _reply()) as net:
        _get("http://publisher.example/")
        _get("https://publisher.example:80/")
    assert net.connects == [(FIRST, 80), (FIRST, 80)]
    assert b"\r\nHost: publisher.example\r\n" in net.sockets[0].sent
    assert b"\r\nHost: publisher.example:80\r\n" in net.sockets[1].sent
    assert net.server_names == ["publisher.example"]  # the https request only


def test_resolves_once_so_a_changed_dns_answer_is_never_used():
    answers = iter([(FIRST,), ("10.0.0.5",)])
    with Net(_reply()) as net:
        sf.bounded_get("https://rebind.example/", resolver=lambda h, p: next(answers))
    # conftest also fails the test if the transport performed its own lookup
    assert net.connects == [(FIRST, 443)]
    assert next(answers) == ("10.0.0.5",)


def test_falls_back_only_across_validated_addresses():
    with Net(_reply(), refuse=[FIRST]) as net:
        assert _get("https://publisher.example/", (FIRST, SECOND)).content == b"ok"
    assert net.connects == [(FIRST, 443), (SECOND, 443)]
    assert net.sockets[0].closed

    with Net(refuse=[FIRST]) as net:
        with pytest.raises(sf.FetchError):
            _get("https://publisher.example/")
    assert net.connects == [(FIRST, 443)]


def test_ipv6_address_uses_ipv6_socket():
    address = "2606:4700:4700::1111"
    with Net(_reply()) as net:
        _get("https://publisher.example/", (address,))
    assert net.connects == [(address, 443)]
    assert net.sockets[0].family == socket.AF_INET6


@pytest.mark.parametrize(
    "addresses",
    [(), ("publisher.example",), ("127.0.0.1",), (FIRST, "10.0.0.1")],
)
def test_transport_refuses_anything_but_public_ip_literals(addresses):
    with Net() as net:
        with pytest.raises(sf.UnsafeURLError):
            sf.pinned_get("https://publisher.example/", addresses=addresses, timeout=(1, 2))
    assert net.sockets == []


@pytest.mark.parametrize("address", ["2002:7f00:1::1", "fec0::1", "64:ff9b::a00:1"])
def test_embedded_and_site_local_ipv6_are_not_public(address):
    assert not sf._is_public_ip(address)


def test_tls_context_verifies_certificate_and_hostname():
    contexts = []
    real = ssl.create_default_context

    def capture():
        context = real()
        contexts.append(context)
        context.wrap_socket = lambda sock, server_hostname: sock
        return context

    with Net(_reply()):
        with mock.patch.object(sf.ssl, "create_default_context", capture):
            _get("https://publisher.example/")
    assert contexts[0].check_hostname is True
    assert contexts[0].verify_mode == ssl.CERT_REQUIRED


def test_certificate_failure_sends_nothing_and_does_not_fall_back():
    error = ssl.SSLCertVerificationError("hostname mismatch")
    with Net(tls_error=error) as net:
        with pytest.raises(sf.FetchError):
            _get("https://publisher.example/", (FIRST, SECOND))
    assert net.connects == [(FIRST, 443)]
    assert net.sockets[0].sent == b"" and net.sockets[0].closed


def test_each_redirect_hop_is_resolved_and_pinned_again():
    hop = _reply(b"", b"302 Found", [b"Location: https://other.example/b", b"Content-Length: 0"])
    addresses = {"start.example": (FIRST,), "other.example": (SECOND,)}
    with Net(hop, _reply()) as net:
        result = sf.bounded_get("https://start.example/a", resolver=lambda h, p: addresses[h])
    assert result.url == "https://other.example/b"
    assert net.connects == [(FIRST, 443), (SECOND, 443)]
    assert net.server_names == ["start.example", "other.example"]

    addresses["other.example"] = ("169.254.169.254",)
    with Net(hop) as net:
        with pytest.raises(sf.UnsafeURLError):
            sf.bounded_get("https://start.example/a", resolver=lambda h, p: addresses[h])
    assert net.connects == [(FIRST, 443)]


def test_chunked_body_is_decoded_and_capped():
    chunked = _reply(b"3\r\nabc\r\n3\r\ndef\r\n0\r\n\r\n", headers=[b"Transfer-Encoding: chunked"])
    with Net(chunked, chunked) as net:
        assert _get("https://publisher.example/").content == b"abcdef"
        with pytest.raises(sf.ResponseTooLargeError):
            _get("https://publisher.example/", max_bytes=4)
    assert all(sock.closed for sock in net.sockets)


@pytest.mark.parametrize(
    "reply",
    [
        _reply(b"abc", headers=[b"Content-Length: 10"]),
        _reply(b"3\r\nab", headers=[b"Transfer-Encoding: chunked"]),
        _reply(b"\x1f\x8b", headers=[b"Content-Encoding: gzip", b"Content-Length: 2"]),
        b"not http\r\n\r\n",
    ],
    ids=["truncated", "truncated-chunk", "encoded", "malformed"],
)
def test_unusable_responses_fail_closed(reply):
    with Net(reply) as net:
        with pytest.raises(sf.FetchError):
            _get("https://publisher.example/")
    assert net.sockets[0].closed


def test_connect_timeout_and_shared_deadline():
    with Net() as net:
        with mock.patch.object(FakeSocket, "connect", side_effect=socket.timeout("slow")):
            with pytest.raises(sf.FetchTimeoutError):
                _get("https://publisher.example/")
    assert net.sockets[0].closed

    # The second address gets no attempt once the first has used the budget.
    clock = iter([0.0, 0.0, 11.0])
    with Net(refuse=[FIRST]) as net:
        with mock.patch.object(sf.time, "monotonic", lambda: next(clock)):
            with pytest.raises(sf.FetchTimeoutError):
                sf.pinned_get("https://publisher.example/", addresses=(FIRST, SECOND), timeout=(5, 10))
    assert net.connects == [(FIRST, 443)]

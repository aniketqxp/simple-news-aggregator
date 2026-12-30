"""
Deadline and size limits of the pinned transport.

The first group uses a simulated clock. The second uses an in-process socket
pair, so real socket timeouts and file semantics apply.
"""
import io
import socket
import threading
import time
from contextlib import contextmanager
from unittest import mock

import pytest

from src.services import safe_fetch as sf

PUBLIC = "93.184.216.34"
URL = "https://publisher.example/"
HEAD = b"HTTP/1.1 200 OK\r\nContent-Length: 40\r\n\r\n"
CHUNKED = b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n"


def _get(url=URL, **kwargs):
    return sf.bounded_get(url, resolver=lambda h, p: (PUBLIC,), **kwargs)


class Clock:
    now = 0.0

    def __call__(self):
        return self.now


class Trickle(io.RawIOBase):
    """Delivers (delay_seconds, bytes) parts, honouring the socket timeout."""

    def __init__(self, sock, parts):
        self.sock, self.parts = sock, list(parts)

    def readable(self):
        return True

    def readinto(self, buffer):
        if not self.parts:
            return 0
        delay, data = self.parts.pop(0)
        if delay > self.sock.timeout:
            self.sock.clock.now += self.sock.timeout
            raise socket.timeout("timed out")
        self.sock.clock.now += delay
        count = min(len(buffer), len(data))
        buffer[:count] = data[:count]
        if count < len(data):
            self.parts.insert(0, (0, data[count:]))
        return count


class SimSocket:
    def __init__(self, clock, parts, connect_delay=0, tls_delay=0):
        self.clock, self.parts = clock, parts
        self.connect_delay, self.tls_delay = connect_delay, tls_delay
        self.timeout, self.closed = None, False

    def settimeout(self, value):
        self.timeout = value

    def _wait(self, delay):
        if delay > self.timeout:
            self.clock.now += self.timeout
            raise socket.timeout("timed out")
        self.clock.now += delay

    def connect(self, address):
        self._wait(self.connect_delay)

    def handshake(self, sock, server_hostname):
        self._wait(self.tls_delay)
        return sock

    def sendall(self, data):
        pass

    def makefile(self, mode, buffering=None):
        return Trickle(self, self.parts)

    def close(self):
        self.closed = True


@contextmanager
def simulated(parts, **delays):
    clock = Clock()
    sock = SimSocket(clock, parts, **delays)
    context = mock.Mock(wrap_socket=sock.handshake)
    with mock.patch.object(sf.socket, "socket", return_value=sock), \
         mock.patch.object(sf.ssl, "create_default_context", return_value=context), \
         mock.patch.object(sf.time, "monotonic", clock):
        yield sock


def _bytewise(data, delay):
    return [(delay, data[i:i + 1]) for i in range(len(data))]


def test_slow_but_within_budget_response_succeeds():
    parts = [(1, HEAD[:10]), (1, HEAD[10:]), (1, b"x" * 20), (1, b"y" * 20)]
    with simulated(parts, connect_delay=1, tls_delay=1) as sock:
        result = _get(deadline_seconds=10)
        assert result.content == b"x" * 20 + b"y" * 20
        assert sock.clock.now == 6 and sock.closed


@pytest.mark.parametrize(
    "parts",
    [
        _bytewise(HEAD, 1),
        [(0, HEAD)] + _bytewise(b"x" * 40, 1),
        [(0, CHUNKED)] + _bytewise(b"28\r\n" + b"x" * 40, 1),
        [(0, CHUNKED + b"1\r\nx\r\n0\r\n")] + [(1, b"T: t\r\n")] * 40,
        [(0, b"HTTP/1.1 200 OK\r\n"), (60, b"\r\n")],
    ],
    ids=["header", "body", "chunk", "trailer", "stall"],
)
def test_slow_response_stops_at_the_total_deadline(parts):
    # Each gap is far below the deadline; only the total can stop these.
    with simulated(parts) as sock:
        with pytest.raises(sf.FetchTimeoutError):
            _get(deadline_seconds=10)
        assert sock.clock.now == pytest.approx(10) and sock.closed


def test_connect_tls_and_headers_share_one_budget():
    with simulated([(3, HEAD), (0, b"x" * 40)], connect_delay=4, tls_delay=4) as sock:
        with pytest.raises(sf.FetchTimeoutError):
            _get(deadline_seconds=10)
        assert sock.clock.now == pytest.approx(10) and sock.closed

    with simulated([], connect_delay=1, tls_delay=60) as sock:
        with pytest.raises(sf.FetchTimeoutError):
            _get(deadline_seconds=10)
        assert sock.clock.now == pytest.approx(10) and sock.closed


@pytest.mark.parametrize(
    "reply",
    [
        b"HTTP/1.1 200 OK\r\n" + (b"X-Pad: " + b"a" * 2000 + b"\r\n") * 50 + b"\r\n",
        b"HTTP/1.1 100 Continue\r\n\r\n" * 4000 + HEAD + b"x" * 40,
        CHUNKED + b"1\r\nx\r\n0\r\n" + b"T: t\r\n" * 20000 + b"\r\n",
        CHUNKED + (b"1;" + b"e" * 1000 + b"\r\nx\r\n") * 100 + b"0\r\n\r\n",
    ],
    ids=["headers", "interim-responses", "trailers", "chunk-framing"],
)
def test_oversized_wire_data_is_refused(reply):
    with simulated([(0, reply)]) as sock:
        with pytest.raises(sf.ResponseTooLargeError):
            _get(max_bytes=1000)
        assert sock.closed


def test_full_size_body_is_not_hit_by_the_wire_limit():
    size = 300 * 1024
    head = b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\n\r\n" % size
    with simulated([(0, head + b"x" * size)]):
        assert len(_get(max_bytes=size).content) == size


class Paired(socket.socket):
    """One end of a socket pair standing in for the connected server socket."""

    def connect(self, address):
        pass


@contextmanager
def paired(feed):
    near, far = socket.socketpair()
    client = Paired(fileno=near.detach())
    stop = threading.Event()
    server = threading.Thread(target=feed, args=(far, stop), daemon=True)
    server.start()
    try:
        with mock.patch.object(sf.socket, "socket", return_value=client):
            yield
    finally:
        stop.set()
        server.join(5)
        far.close()
        client.close()


def _send(*parts, gap=0.0):
    def feed(far, stop):
        far.recv(65536)
        for part in parts:
            if stop.wait(gap):
                return
            try:
                far.sendall(part)
            except OSError:
                return
        stop.wait(10)

    return feed


def test_real_socket_normal_response_survives_connection_close():
    head = b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: 40000\r\n\r\n"
    with paired(_send(head, b"x" * 40000)):
        assert _get("http://publisher.example/").content == b"x" * 40000


@pytest.mark.parametrize(
    "parts",
    [[bytes([b]) for b in HEAD], [HEAD] + [b"x"] * 40],
    ids=["header", "body"],
)
def test_real_socket_trickle_stops_at_the_total_deadline(parts):
    with paired(_send(*parts, gap=0.05)):
        started = time.monotonic()
        with pytest.raises(sf.FetchTimeoutError):
            _get("http://publisher.example/", deadline_seconds=0.5)
    assert 0.4 < time.monotonic() - started < 1.5


def test_real_tls_handshake_stall_stops_at_the_deadline():
    with paired(lambda far, stop: stop.wait(10)):
        started = time.monotonic()
        with pytest.raises(sf.FetchTimeoutError):
            _get(deadline_seconds=0.5)
    assert time.monotonic() - started < 1.5

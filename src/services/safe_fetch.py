"""
Bounded, fail-closed HTTP GET helper for outbound news fetching.

Protections enforced:
- Scheme allowlist (default: https/http; RSS restricts to https only).
- Port allowlist (default: 80/443).
- Exact hostname allowlist when supplied (never substring matching).
- Rejects embedded URL credentials (user:pass@host) and control characters.
- Resolves every hostname via socket.getaddrinfo and verifies that ALL returned
  addresses are globally routable public IPs (rejecting loopback, private,
  link-local, multicast, reserved, unspecified, RFC 6598 CGNAT, and
  IPv4-mapped IPv6 encodings of those ranges).
- Disables automatic redirects and re-validates scheme, host, port, allowed
  hosts, and resolved addresses on EVERY redirect hop up to max_redirects.
- Enforces a total elapsed monotonic deadline across validation, redirects,
  and chunked body streaming.
- Enforces a streaming response body byte cap (plus early Content-Length check).

Connection policy (DNS rebinding / TOCTOU):
- Each hop resolves the hostname once. The default transport (pinned_get) opens
  its socket only to those validated IP literals and never resolves again.
- The URL hostname is still used for the Host header, TLS SNI and certificate
  verification.
- Proxy environment variables are ignored: connections are direct, so a host
  that can only egress through a proxy fails closed.

Not covered here:
- The policy trusts that a globally routable address is not an internal
  service. Networks that route public ranges internally (or NAT/redirect
  outbound traffic) still need egress filtering at the network layer.
- A stalled system resolver cannot be interrupted. A fixed number of daemon
  lookup threads may remain occupied; further lookups fail closed until one
  finishes. Standalone validate_public_url has no deadline.
- Parsing the returned body and any caller work are outside the deadline.
- A caller-supplied transport is responsible for honouring `addresses`, the
  deadline and the wire limits; only pinned_get enforces the last.

Transport limits (pinned_get):
- One deadline covers connect, TLS handshake, request send, headers and body:
  the socket timeout is reset to the time remaining before each operation.
- Status line, interim responses and headers are capped at MAX_HEADER_BYTES;
  chunk framing, trailers and body share a second cap derived from max_bytes.
"""
from __future__ import annotations

import http.client
import io
import ipaddress
import socket
import ssl
import threading
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Optional, Tuple
from urllib.parse import quote, urljoin, urlsplit

# RFC 6598 Carrier-Grade NAT (explicitly guarded for Python < 3.11 edge cases)
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")

# Wire bytes accepted before the headers are complete (includes read-ahead).
MAX_HEADER_BYTES = 64 * 1024

# No queue: stalled lookups retain their slot until they actually finish.
MAX_RESOLVER_WORKERS = 8
_RESOLVER_SLOTS = threading.BoundedSemaphore(MAX_RESOLVER_WORKERS)

_REDIRECT_STATUSES = frozenset({301, 302, 303, 307, 308})


class FetchError(Exception):
    """Base error for bounded fetch failures."""


class UnsafeURLError(FetchError):
    """Raised when a URL or redirect violates scheme, host, port, or IP policy."""


class FetchTimeoutError(FetchError):
    """Raised when the total elapsed fetch deadline is exceeded."""


class ResponseTooLargeError(FetchError):
    """Raised when the response body exceeds the configured byte cap."""


class FetchHTTPError(FetchError):
    """Raised when the upstream server returns a non-2xx status code."""


@dataclass(frozen=True)
class BoundedResponse:
    """Minimal immutable response returned by bounded_get."""

    url: str
    status_code: int
    headers: Dict[str, str]
    content: bytes
    redirects: int = 0


def _is_public_ip(raw_ip: str) -> bool:
    """Return True only when raw_ip is a globally routable public IP address."""
    try:
        addr = ipaddress.ip_address(raw_ip)
    except ValueError:
        return False

    # Unwrap IPv4-mapped IPv6 (e.g., ::ffff:127.0.0.1) so IPv4 rules apply.
    if isinstance(addr, ipaddress.IPv6Address) and addr.ipv4_mapped is not None:
        addr = addr.ipv4_mapped

    # 6to4 embeds an arbitrary IPv4 address; site-local is internal. Older
    # Pythons report both as global.
    if isinstance(addr, ipaddress.IPv6Address) and (addr.sixtofour or addr.is_site_local):
        return False

    if (
        addr.is_private
        or addr.is_loopback
        or addr.is_link_local
        or addr.is_multicast
        or addr.is_reserved
        or addr.is_unspecified
        or not addr.is_global
    ):
        return False

    if isinstance(addr, ipaddress.IPv4Address) and addr in _CGNAT_NETWORK:
        return False

    return True


def resolve_host(hostname: str, port: int) -> Tuple[str, ...]:
    """Resolve hostname to a tuple of IP address strings via socket.getaddrinfo."""
    try:
        infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise UnsafeURLError(f"DNS resolution failed for {hostname!r}: {exc}") from exc

    addresses = []
    for info in infos:
        sockaddr = info[4]
        if sockaddr and sockaddr[0]:
            addresses.append(sockaddr[0])
    if not addresses:
        raise UnsafeURLError(f"No IP addresses resolved for {hostname!r}")
    return tuple(dict.fromkeys(addresses))


def _resolve_with_deadline(resolve, hostname, port, deadline):
    """Bound caller wait and cap even permanently stuck resolver work."""
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise FetchTimeoutError("Total fetch deadline exceeded before DNS resolution")
    slots = _RESOLVER_SLOTS
    if not slots.acquire(blocking=False):
        raise FetchError("DNS resolver capacity exhausted")

    done = threading.Event()
    result = []

    def run():
        try:
            # Materialize here: an injected resolver may return a lazy iterable.
            result.append((True, tuple(resolve(hostname, port))))
        except BaseException as exc:
            result.append((False, exc))
        finally:
            slots.release()
            done.set()

    try:
        threading.Thread(target=run, name="bounded-dns", daemon=True).start()
    except BaseException:
        slots.release()
        raise

    remaining = deadline - time.monotonic()
    if remaining <= 0 or not done.wait(remaining) or time.monotonic() >= deadline:
        raise FetchTimeoutError("Total fetch deadline exceeded during DNS resolution")
    success, value = result[0]
    if not success:
        raise value
    return value


def validate_public_url(
    url: str,
    *,
    allowed_schemes: Iterable[str] = ("https", "http"),
    allowed_ports: Iterable[int] = (80, 443),
    allowed_hosts: Optional[Iterable[str]] = None,
    resolver: Optional[Callable[[str, int], Iterable[str]]] = None,
) -> str:
    """
    Validate URL structure, scheme, port, optional exact host allowlist, and
    ensure every resolved IP address is globally routable public.

    Returns the stripped URL on success; raises UnsafeURLError on failure.
    """
    return _validate(
        url,
        allowed_schemes=allowed_schemes,
        allowed_ports=allowed_ports,
        allowed_hosts=allowed_hosts,
        resolver=resolver,
    )[0]


def _validate(
    url: str,
    *,
    allowed_schemes: Iterable[str],
    allowed_ports: Iterable[int],
    allowed_hosts: Optional[Iterable[str]],
    resolver: Optional[Callable[[str, int], Iterable[str]]],
    deadline: Optional[float] = None,
) -> Tuple[str, Tuple[str, ...]]:
    """validate_public_url, also returning the addresses that passed the check."""
    if not isinstance(url, str):
        raise UnsafeURLError("URL must be a string")

    cleaned = url.strip()
    if not cleaned:
        raise UnsafeURLError("URL is empty")

    if any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in cleaned):
        raise UnsafeURLError("URL contains control characters")

    try:
        parts = urlsplit(cleaned)
    except ValueError as exc:
        raise UnsafeURLError(f"Malformed URL: {exc}") from exc

    scheme = parts.scheme.lower()
    schemes = {s.lower() for s in allowed_schemes}
    if scheme not in schemes:
        raise UnsafeURLError(f"Disallowed URL scheme: {scheme!r}")

    if parts.username is not None or parts.password is not None:
        raise UnsafeURLError("Embedded credentials in URL are not allowed")

    hostname = (parts.hostname or "").lower().rstrip(".")
    if not hostname:
        raise UnsafeURLError("URL is missing a hostname")

    try:
        port = parts.port
    except ValueError as exc:
        raise UnsafeURLError(f"Invalid port in URL: {exc}") from exc

    default_port = 443 if scheme == "https" else 80
    effective_port = default_port if port is None else port
    if effective_port not in set(allowed_ports):
        raise UnsafeURLError(f"Disallowed port: {effective_port}")

    if allowed_hosts is not None:
        host_allowlist = {h.lower().rstrip(".") for h in allowed_hosts}
        if hostname not in host_allowlist:
            raise UnsafeURLError(f"Host {hostname!r} is not in allowlist")

    # Reject literal non-public IPs directly without DNS lookup.
    try:
        ipaddress.ip_address(hostname)
    except ValueError:
        is_literal_ip = False
    else:
        is_literal_ip = True

    if is_literal_ip:
        addresses = (hostname,)
    else:
        resolve = resolver or resolve_host
        addresses = (
            _resolve_with_deadline(resolve, hostname, effective_port, deadline)
            if deadline is not None else tuple(resolve(hostname, effective_port))
        )
        if not addresses:
            raise UnsafeURLError(f"No IP addresses resolved for {hostname!r}")

    for ip in addresses:
        if not _is_public_ip(ip):
            raise UnsafeURLError(f"Host {hostname!r} resolved to non-public address {ip!r}")

    return cleaned, addresses


class _BoundedReader(io.RawIOBase):
    """Applies the connection's deadline and wire-byte limit to every receive."""

    def __init__(self, conn, sock):
        self._conn = conn
        self._sock = sock
        # Holds a reference that keeps the socket open after conn.close().
        self._raw = sock.makefile("rb", buffering=0)

    def readable(self):
        return True

    def readinto(self, buffer):
        conn = self._conn
        self._sock.settimeout(conn.remaining())
        count = self._raw.readinto(buffer)
        conn.received += count or 0
        if conn.received > conn.wire_limit:
            raise ResponseTooLargeError(
                f"Response exceeded {conn.wire_limit} bytes on the wire"
            )
        return count

    def close(self):
        self._raw.close()
        super().close()


class _BoundedSocket:
    """The part of the socket interface http.client uses, with limits applied."""

    def __init__(self, conn, sock):
        self._conn = conn
        self._sock = sock

    def sendall(self, data):
        self._sock.settimeout(self._conn.remaining())
        self._sock.sendall(data)

    def makefile(self, mode):
        return io.BufferedReader(_BoundedReader(self._conn, self._sock))

    def close(self):
        self._sock.close()


class _PinnedConnection(http.client.HTTPConnection):
    """HTTP(S) connection that dials only pre-validated IP literals."""

    def __init__(self, host, port, addresses, tls, connect_timeout, deadline):
        # default_port controls whether http.client puts ":port" in Host.
        self.default_port = 443 if tls else 80
        super().__init__(host, port)
        self._addresses = addresses
        self._tls = tls
        self._connect_timeout = connect_timeout
        self._deadline = deadline
        self.received = 0
        self.wire_limit = MAX_HEADER_BYTES

    def remaining(self) -> float:
        left = self._deadline - time.monotonic()
        if left <= 0:
            raise socket.timeout("total fetch deadline exceeded")
        return left

    def connect(self):
        # A hostname here would make socket.connect() resolve it again.
        if not self._addresses or not all(map(_is_public_ip, self._addresses)):
            raise UnsafeURLError(f"No validated public address for {self.host!r}")

        failure = None
        for ip in self._addresses:
            left = self.remaining()
            family = socket.AF_INET6 if ":" in ip else socket.AF_INET
            sock = None
            try:
                sock = socket.socket(family, socket.SOCK_STREAM)
                sock.settimeout(min(self._connect_timeout, left))
                sock.connect((ip, self.port))
                break
            except OSError as exc:
                failure = exc
                if sock is not None:
                    sock.close()
        else:
            raise failure

        try:
            sock.settimeout(self.remaining())
            if self._tls:
                context = ssl.create_default_context()
                sock = context.wrap_socket(sock, server_hostname=self.host)
        except BaseException:
            sock.close()
            raise
        self.sock = _BoundedSocket(self, sock)


class _PinnedResponse:
    """The status_code/headers/iter_content/close surface bounded_get reads."""

    def __init__(self, conn, response):
        self._conn = conn
        self._response = response
        self.status_code = response.status
        self.headers = dict(response.getheaders())

    def iter_content(self, chunk_size=16384):
        encoding = (self._response.getheader("Content-Encoding") or "").strip().lower()
        if encoding not in ("", "identity"):
            # Nothing here decompresses, so never hand encoded bytes to a parser.
            raise FetchError(f"Unsupported Content-Encoding: {encoding!r}")
        try:
            while not self._response.isclosed():
                # read1 returns after one socket read, keeping deadline checks frequent.
                chunk = self._response.read1(chunk_size)
                if not chunk:
                    break
                yield chunk
        except socket.timeout as exc:
            raise FetchTimeoutError(f"Streaming read timed out: {exc}") from exc
        except (OSError, http.client.HTTPException) as exc:
            raise FetchError(f"Streaming read failed: {exc}") from exc
        # read1 reports an early close as EOF rather than raising.
        if self._response.length:
            raise FetchError("Response body was truncated")

    def close(self):
        self._response.close()
        self._conn.close()


def pinned_get(
    url: str,
    *,
    addresses: Tuple[str, ...],
    headers: Optional[Dict[str, str]] = None,
    timeout: Tuple[float, float],
    max_bytes: int = 1024 * 1024,
) -> _PinnedResponse:
    """
    GET url over a socket connected to one of `addresses` (already validated).

    Does not resolve DNS, follow redirects, or use proxies. `timeout` is
    (per-address connect timeout, total time remaining). `max_bytes` sizes the
    wire limit for what follows the headers; bounded_get enforces the body cap.
    """
    parts = urlsplit(url)
    tls = parts.scheme.lower() == "https"
    host = (parts.hostname or "").rstrip(".")
    port = parts.port or (443 if tls else 80)
    target = parts.path or "/"
    if parts.query:
        target += "?" + parts.query
    target = quote(target, safe="!#$%&'()*+,/:;=?@[]~")

    # Host is derived from the URL; a caller value must not override it.
    send_headers = {
        k: v for k, v in (headers or {}).items()
        if k.lower() not in ("host", "accept-encoding", "connection")
    }
    send_headers["Accept-Encoding"] = "identity"
    send_headers["Connection"] = "close"

    conn = _PinnedConnection(
        host, port, addresses, tls, timeout[0], time.monotonic() + timeout[1]
    )
    try:
        conn.request("GET", target, headers=send_headers)
        response = conn.getresponse()
        # Room for chunk framing and trailers on top of a full-size body.
        conn.wire_limit = conn.received + 2 * max_bytes + MAX_HEADER_BYTES
        return _PinnedResponse(conn, response)
    except socket.timeout as exc:
        conn.close()
        raise FetchTimeoutError(f"Request timed out: {exc}") from exc
    except (OSError, http.client.HTTPException, ValueError) as exc:
        conn.close()
        raise FetchError(f"Request failed: {exc}") from exc
    except BaseException:
        conn.close()
        raise


def bounded_get(
    url: str,
    *,
    headers: Optional[Dict[str, str]] = None,
    deadline_seconds: float = 10.0,
    max_bytes: int = 1024 * 1024,
    max_redirects: int = 3,
    allowed_schemes: Iterable[str] = ("https", "http"),
    allowed_ports: Iterable[int] = (80, 443),
    allowed_hosts: Optional[Iterable[str]] = None,
    allowed_content_types: Optional[Iterable[str]] = None,
    chunk_size: int = 16384,
    transport: Optional[Callable] = None,
    resolver: Optional[Callable[[str, int], Iterable[str]]] = None,
) -> BoundedResponse:
    """
    Perform a bounded HTTP GET with URL/IP validation, connection pinned to the
    validated addresses, manual redirect validation, a total monotonic deadline,
    and a streaming byte cap.
    """
    if deadline_seconds <= 0:
        raise FetchTimeoutError("Deadline already exhausted before request")
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    if max_redirects < 0:
        raise ValueError("max_redirects must be non-negative")

    send = transport or pinned_get
    allowed_ct = (
        {ct.split(";", 1)[0].strip().lower() for ct in allowed_content_types}
        if allowed_content_types is not None
        else None
    )

    deadline = time.monotonic() + deadline_seconds
    current_url = url

    for hop in range(max_redirects + 1):
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchTimeoutError("Total fetch deadline exceeded")

        current_url, addresses = _validate(
            current_url,
            allowed_schemes=allowed_schemes,
            allowed_ports=allowed_ports,
            allowed_hosts=allowed_hosts,
            resolver=resolver,
            deadline=deadline,
        )

        # Re-check remaining time in case DNS resolution consumed the budget.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchTimeoutError("Total fetch deadline exceeded during validation")

        connect_timeout = min(remaining, 5.0)
        response = send(
            current_url,
            addresses=addresses,
            headers=headers or {},
            timeout=(connect_timeout, remaining),
            max_bytes=max_bytes,
        )

        try:
            status = int(response.status_code)
            resp_headers = {k: v for k, v in (response.headers or {}).items()}

            if status in _REDIRECT_STATUSES:
                location = None
                for k, v in resp_headers.items():
                    if k.lower() == "location":
                        location = v
                        break
                if not location:
                    raise UnsafeURLError("Redirect response missing Location header")
                if hop >= max_redirects:
                    raise UnsafeURLError(f"Exceeded max redirects ({max_redirects})")
                current_url = urljoin(current_url, location.strip())
                continue

            if not (200 <= status < 300):
                raise FetchHTTPError(f"Upstream returned HTTP {status}")

            if allowed_ct is not None:
                raw_ct = ""
                for k, v in resp_headers.items():
                    if k.lower() == "content-type":
                        raw_ct = v
                        break
                media_type = raw_ct.split(";", 1)[0].strip().lower()
                if media_type and media_type not in allowed_ct:
                    raise FetchError(f"Disallowed Content-Type: {media_type!r}")

            for k, v in resp_headers.items():
                if k.lower() == "content-length":
                    try:
                        declared_length = int(v.strip())
                    except ValueError:
                        declared_length = None
                    if declared_length is not None and declared_length > max_bytes:
                        raise ResponseTooLargeError(
                            f"Declared Content-Length {declared_length} exceeds limit {max_bytes}"
                        )
                    break

            chunks = []
            total = 0
            for chunk in response.iter_content(chunk_size=chunk_size):
                if time.monotonic() >= deadline:
                    raise FetchTimeoutError("Total fetch deadline exceeded while streaming")
                if not chunk:
                    continue
                total += len(chunk)
                if total > max_bytes:
                    raise ResponseTooLargeError(
                        f"Response body exceeded limit of {max_bytes} bytes"
                    )
                chunks.append(chunk)

            return BoundedResponse(
                url=current_url,
                status_code=status,
                headers=resp_headers,
                content=b"".join(chunks),
                redirects=hop,
            )
        finally:
            close = getattr(response, "close", None)
            if callable(close):
                close()

    raise UnsafeURLError(f"Exceeded max redirects ({max_redirects})")

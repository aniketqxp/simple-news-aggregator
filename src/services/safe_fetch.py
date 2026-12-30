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

Known remaining risk (do NOT claim DNS rebinding protection):
- Because `requests`/`urllib3` performs its own DNS lookup when opening the TCP
  socket, pre-flight validation with `socket.getaddrinfo` cannot pin the
  connected IP address. A malicious DNS server could return a public IP during
  validation and a private/loopback IP during connect (DNS rebinding / TOCTOU).
- For production deployments, enforce egress filtering at the network/OS/proxy
  layer or use a dedicated SSRF-safe egress proxy with IP pinning.
"""
from __future__ import annotations

import ipaddress
import socket
import time
from dataclasses import dataclass
from typing import Callable, Dict, Iterable, Optional, Tuple
from urllib.parse import urljoin, urlsplit

import requests

# RFC 6598 Carrier-Grade NAT (explicitly guarded for Python < 3.11 edge cases)
_CGNAT_NETWORK = ipaddress.ip_network("100.64.0.0/10")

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
        addresses = tuple(resolve(hostname, effective_port))
        if not addresses:
            raise UnsafeURLError(f"No IP addresses resolved for {hostname!r}")

    for ip in addresses:
        if not _is_public_ip(ip):
            raise UnsafeURLError(f"Host {hostname!r} resolved to non-public address {ip!r}")

    return cleaned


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
    requests_get: Optional[Callable] = None,
    resolver: Optional[Callable[[str, int], Iterable[str]]] = None,
) -> BoundedResponse:
    """
    Perform a bounded HTTP GET with pre-flight URL/IP validation, manual
    redirect validation, a total monotonic deadline, and a streaming byte cap.

    NOTE: Does NOT provide DNS-rebinding (TOCTOU) protection when backed by
    `requests.get` because `urllib3` resolves DNS independently at connect time.
    """
    if deadline_seconds <= 0:
        raise FetchTimeoutError("Deadline already exhausted before request")
    if max_bytes <= 0:
        raise ValueError("max_bytes must be positive")
    if max_redirects < 0:
        raise ValueError("max_redirects must be non-negative")

    getter = requests_get or requests.get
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

        current_url = validate_public_url(
            current_url,
            allowed_schemes=allowed_schemes,
            allowed_ports=allowed_ports,
            allowed_hosts=allowed_hosts,
            resolver=resolver,
        )

        # Re-check remaining time in case DNS resolution consumed the budget.
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise FetchTimeoutError("Total fetch deadline exceeded during validation")

        connect_timeout = min(remaining, 5.0)
        try:
            response = getter(
                current_url,
                headers=headers or {},
                timeout=(connect_timeout, remaining),
                stream=True,
                allow_redirects=False,
            )
        except requests.exceptions.Timeout as exc:
            raise FetchTimeoutError(f"Request timed out: {exc}") from exc
        except requests.exceptions.RequestException as exc:
            raise FetchError(f"Request failed: {exc}") from exc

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
            try:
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
            except requests.exceptions.Timeout as exc:
                raise FetchTimeoutError(f"Streaming read timed out: {exc}") from exc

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

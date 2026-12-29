import socket

import pytest

_LOOPBACK = {"127.0.0.1", "::1", "localhost"}


@pytest.fixture(autouse=True)
def block_outside_network(monkeypatch):
    """Record and refuse any non-loopback lookup or connection during tests."""
    attempts = []
    real_connect, real_lookup = socket.socket.connect, socket.getaddrinfo

    def check(host):
        if host not in _LOOPBACK:
            attempts.append(host)
            raise OSError(f"outside network blocked in tests: {host}")

    def connect(sock, address):
        if isinstance(address, tuple):
            check(address[0])
        return real_connect(sock, address)

    def lookup(host, *args, **kwargs):
        check(host)
        return real_lookup(host, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", connect)
    monkeypatch.setattr(socket, "getaddrinfo", lookup)
    yield attempts
    # The pipeline swallows errors, so fail here if anything tried to get out
    assert not attempts, f"test attempted outside network access: {attempts}"

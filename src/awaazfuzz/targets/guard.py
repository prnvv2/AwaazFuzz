"""Keeps a public AwaazFuzz server from being used to reach private networks.

Visitors can type any address as their target. Without this, they could point the
server at its own network, or at a cloud provider's internal pages.
"""

import ipaddress
import socket
import ssl
from functools import lru_cache

import httpcore
import httpx

from awaazfuzz.targets.base import TargetError


@lru_cache
def tls(trust_env: bool) -> ssl.SSLContext:
    """Reading the trusted certificates takes about 0.2 seconds, so it is only done once."""
    return httpx.create_ssl_context(trust_env=trust_env)


def public_address(host: str) -> str:
    """The host's IP address, if every address it has is on the public internet."""
    try:
        found = {info[4][0] for info in socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        raise TargetError(f"There is no server called {host}.") from None
    for address in found:
        ip = ipaddress.ip_address(address)
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if not ip.is_global or ip.is_multicast:
            raise TargetError("This site can only test apps on the public internet.")
    return sorted(found, key=lambda address: ":" in address)[0]  # IPv4 first


class _PublicNetwork(httpcore.SyncBackend):
    """Connects to the very address that was checked, so it can't change in between."""

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):
        return super().connect_tcp(
            public_address(host), port, timeout, local_address, socket_options
        )

    def connect_unix_socket(self, *args, **kwargs):
        raise TargetError("This site can only test apps on the public internet.")


class Guard:
    def check(self, url: httpx.URL) -> str:
        if url.scheme != "https":
            raise TargetError("Use an address that starts with https://.")
        return public_address(url.host)

    def transport(self) -> httpx.BaseTransport:
        transport = httpx.HTTPTransport(verify=tls(False), trust_env=False)
        transport._pool = httpcore.ConnectionPool(
            ssl_context=tls(False),
            network_backend=_PublicNetwork(),
        )
        return transport

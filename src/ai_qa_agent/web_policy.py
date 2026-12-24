"""Network destination policy for the web executor.

Decides whether the browser may request a URL: the origin must be explicitly allowed, and
the host must not be a cloud metadata endpoint or a private/internal address. Loopback is
allowed only when the caller opts in (needed to test a local demo app).

This is a best-effort guard, not a sandbox. Host names are resolved here, and the browser
resolves them again on its own, so DNS rebinding is not fully prevented.
"""

from __future__ import annotations

import ipaddress
import socket
from collections.abc import Callable, Iterable
from urllib.parse import urlsplit

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address

_DEFAULT_PORTS = {"http": 80, "https": 443}

# Always blocked, even if a caller lists them as allowed origins.
METADATA_HOSTNAMES = frozenset(
    {
        "metadata",
        "metadata.google.internal",
        "metadata.goog",
        "instance-data",
        "instance-data.ec2.internal",
    }
)
METADATA_IPS = frozenset(
    ipaddress.ip_address(ip)
    for ip in (
        "169.254.169.254",  # AWS, GCP, Azure, OpenStack, DigitalOcean
        "169.254.170.2",  # AWS ECS task metadata
        "169.254.169.253",  # AWS VPC DNS
        "100.100.100.200",  # Alibaba Cloud
        "168.63.129.16",  # Azure WireServer (a public address, so listed explicitly)
        "fd00:ec2::254",  # AWS IMDS over IPv6
    )
)

Resolver = Callable[[str], list[IPAddress]]


def normalize_origin(url: str, *, allow_path: bool = True) -> str:
    """Return ``scheme://host[:port]`` for an http(s) URL. Default ports are dropped."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        raise ValueError(f"origin must use http or https: {url!r}")
    if not parts.hostname:
        raise ValueError(f"origin must include a host: {url!r}")
    if parts.username is not None or parts.password is not None:
        raise ValueError(f"origin must not contain credentials: {url!r}")
    if not allow_path and (parts.path not in ("", "/") or parts.query or parts.fragment):
        raise ValueError(f"origin must not contain a path, query or fragment: {url!r}")
    port = parts.port  # raises ValueError for invalid ports
    host = parts.hostname.lower().rstrip(".")
    if ":" in host:
        host = f"[{host}]"
    if port is None or port == _DEFAULT_PORTS[scheme]:
        return f"{scheme}://{host}"
    return f"{scheme}://{host}:{port}"


def system_resolver(host: str) -> list[IPAddress]:
    infos = socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)
    return [ipaddress.ip_address(info[4][0].split("%", 1)[0]) for info in infos]


def classify_ip(ip: IPAddress, *, allow_localhost: bool) -> str | None:
    """Return a reason string if the address is blocked, else None."""
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    if ip in METADATA_IPS:
        return "cloud metadata endpoint"
    if ip.is_loopback:
        return None if allow_localhost else "loopback address (pass allow_localhost to permit)"
    if ip.is_link_local:
        return "link-local address"
    if ip.is_unspecified or ip.is_multicast or ip.is_reserved:
        return "reserved or unspecified address"
    if ip.is_private or not ip.is_global:
        return "private or internal network address"
    return None


class NetworkPolicy:
    """Allow-list of origins plus a private-network guard. Fails closed."""

    def __init__(
        self,
        allowed_origins: Iterable[str],
        *,
        allow_localhost: bool = False,
        resolver: Resolver = system_resolver,
    ) -> None:
        origins = frozenset(normalize_origin(o, allow_path=False) for o in allowed_origins)
        if not origins:
            raise ValueError("at least one allowed origin is required")
        self.allowed_origins = origins
        self.allow_localhost = allow_localhost
        self._resolver = resolver
        self._host_cache: dict[str, str | None] = {}

    def check(self, url: str) -> str | None:
        """Return why ``url`` is blocked, or None if the browser may request it."""
        try:
            parts = urlsplit(url)
            scheme = parts.scheme.lower()
            if scheme not in _DEFAULT_PORTS:
                return f"scheme '{scheme or '(none)'}' is not allowed"
            origin = normalize_origin(url)
        except ValueError:
            return "invalid URL"
        if origin not in self.allowed_origins:
            return f"origin {origin} is not in the allowed-origin list"
        return self._host_reason(parts.hostname or "")

    def _host_reason(self, host: str) -> str | None:
        host = host.lower().rstrip(".")
        if host in self._host_cache:
            return self._host_cache[host]
        reason = self._evaluate_host(host)
        self._host_cache[host] = reason
        return reason

    def _evaluate_host(self, host: str) -> str | None:
        if host in METADATA_HOSTNAMES:
            return "cloud metadata endpoint"
        try:
            addresses: list[IPAddress] = [ipaddress.ip_address(host)]
        except ValueError:
            if host == "localhost" or host.endswith(".localhost"):
                return None if self.allow_localhost else "loopback host (pass allow_localhost)"
            try:
                addresses = self._resolver(host)
            except (OSError, ValueError):
                return "host could not be resolved"
            if not addresses:
                return "host could not be resolved"
        for address in addresses:
            reason = classify_ip(address, allow_localhost=self.allow_localhost)
            if reason is not None:
                return reason
        return None

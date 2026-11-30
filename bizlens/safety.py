"""Rules that keep the collector away from private and internal addresses."""

import ipaddress
import socket
from dataclasses import dataclass

from aiohttp.abc import AbstractResolver, ResolveResult
from aiohttp.helpers import is_ip_address
from aiohttp.resolver import DefaultResolver
from yarl import URL

BLOCKED_SUFFIXES = (".localhost", ".local", ".internal", ".home.arpa")
# IPv6 is limited to global unicast, minus ranges that can embed IPv4 addresses.
GLOBAL_UNICAST_V6 = ipaddress.ip_network("2000::/3")
TUNNEL_V6 = (ipaddress.ip_network("2002::/16"), ipaddress.ip_network("2001::/32"))


class FetchError(Exception):
    """A URL could not be fetched. `reason` is a short machine-readable code."""

    def __init__(self, reason: str, detail: str = "", status: int | None = None):
        super().__init__(f"{reason}: {detail}" if detail else reason)
        self.reason = reason
        self.detail = detail
        self.status = status


@dataclass(frozen=True)
class SafetyPolicy:
    # Exact (ip, port) pairs allowed despite being private. For tests only;
    # never exposed to users.
    test_exceptions: frozenset[tuple[str, int]] = frozenset()
    allowed_ports: frozenset[int] = frozenset({80, 443})

    def address_allowed(self, address: str, port: int) -> bool:
        if (address, port) in self.test_exceptions:
            return True
        return is_public_address(address)

    def port_allowed(self, port: int) -> bool:
        return port in self.allowed_ports or any(
            port == allowed for _, allowed in self.test_exceptions
        )


def is_public_address(address: str) -> bool:
    try:
        ip = ipaddress.ip_address(address)
    except ValueError:
        return False
    if ip.version == 6:
        if ip.scope_id is not None or ip not in GLOBAL_UNICAST_V6:
            return False
        if any(ip in network for network in TUNNEL_V6):
            return False
    return ip.is_global and not ip.is_multicast


def validate_url(url: str, policy: SafetyPolicy) -> URL:
    """Parse with the same parser aiohttp uses, then reject unsafe targets."""
    if any(ord(char) <= 32 or char in "\\\x7f" for char in url):
        raise FetchError("invalid_url", "contains spaces or control characters")
    try:
        parsed = URL(url)
        host = parsed.raw_host
        port = parsed.port
    except (ValueError, UnicodeError) as error:
        raise FetchError("invalid_url", str(error)) from error

    if parsed.scheme not in ("http", "https"):
        raise FetchError("invalid_url", "only http and https are supported")
    if not host:
        raise FetchError("invalid_url", "missing host name")
    if parsed.raw_user is not None or parsed.raw_password is not None:
        raise FetchError("invalid_url", "usernames and passwords are not allowed")
    if port is None or not policy.port_allowed(port):
        raise FetchError("blocked_port", str(port))

    name = host.rstrip(".").lower()
    last_label = name.rsplit(".", 1)[-1]
    # aiohttp connects to anything that looks like an IP without calling the
    # resolver, so every numeric-looking host must be checked here.
    if is_ip_address(host) or last_label.isdigit() or last_label.startswith("0x"):
        if not policy.address_allowed(host, port):
            raise FetchError("blocked_address", host)
        return parsed

    if "." not in name or name.endswith(BLOCKED_SUFFIXES):
        raise FetchError("blocked_address", host)
    return parsed


class SafeResolver(AbstractResolver):
    """Checks every resolved address at connect time (covers DNS rebinding)."""

    def __init__(self, policy: SafetyPolicy, inner: AbstractResolver | None = None):
        self.policy = policy
        self.inner = inner or DefaultResolver()

    async def resolve(
        self, host: str, port: int = 0, family: socket.AddressFamily = socket.AF_INET
    ) -> list[ResolveResult]:
        results = await self.inner.resolve(host, port, family)
        # One private address is enough to reject the whole name.
        for result in results:
            if not self.policy.address_allowed(result["host"], result["port"]):
                raise FetchError("blocked_address", f"{host} -> {result['host']}")
        return results

    async def close(self) -> None:
        await self.inner.close()

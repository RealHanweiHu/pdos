"""Outbound calls to tenant-configured hosts reach public addresses only (D884).

A tenant admin sets the base URL of a model connection, an embedding or rerank service and an
MCP connector. Without this check those URLs could point the API or the worker at the cloud
metadata service, at Temporal, PostgreSQL or the search service on loopback, or at any host on
the private network, and send the tenant's credential there.

Every request through `PublicHTTPTransport` / `PublicAsyncHTTPTransport` resolves its host,
refuses the whole answer when any address is not public, and connects to the address it checked
(the TLS name stays the configured host), so a DNS answer cannot change between the check and the
connection. A transport that goes through a server-configured proxy checks the answer but leaves
resolution to the proxy.

Local development and tests that run a stub provider on this machine set
`PDOS_EGRESS_ALLOW_LOOPBACK=1`; that admits loopback only, never other private ranges.
"""

import asyncio
import ipaddress
import os
import socket

import httpx

LOOPBACK_NAMES = frozenset({"localhost", "localhost.", "ip6-localhost"})


class NonPublicAddress(ValueError):
    """The host is, or resolves to, a private, reserved or loopback address."""


def loopback_allowed() -> bool:
    raw = os.environ.get("PDOS_EGRESS_ALLOW_LOOPBACK", "").strip().lower()
    return raw in {"1", "true", "yes", "on"}


def _embedded(address):
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        return address.ipv4_mapped, ()
    inner = ()
    if isinstance(address, ipaddress.IPv6Address):
        inner = (address.sixtofour,) if address.sixtofour else ()
        inner += address.teredo or ()
        if address in ipaddress.ip_network("64:ff9b::/96"):
            inner += (ipaddress.IPv4Address(int(address) & 0xFFFFFFFF),)
    return address, inner


def public_address(value: str, *, allow_loopback: bool = False) -> str:
    """The address when public; `ValueError` if unparsable, `NonPublicAddress` if not."""
    address = ipaddress.ip_address(value)
    address, inner = _embedded(address)
    for item in inner:
        public_address(str(item), allow_loopback=allow_loopback)
    if allow_loopback and address.is_loopback:
        return str(address)
    if (
        not address.is_global
        or address.is_multicast
        or address.is_reserved
        or address.is_loopback
        or address.is_link_local
        or address.is_unspecified
    ):
        raise NonPublicAddress("Private or reserved addresses cannot be called")
    return str(address)


def literal_host_problem(host: str | None) -> str | None:
    """A reason the configured host is refused without DNS, else None (checked when saving)."""
    if not host:
        return "缺少服务地址。"
    name = host.strip("[]").lower()
    if name in LOOPBACK_NAMES or name.endswith(".localhost"):
        return None if loopback_allowed() else "服务地址不能指向本机。"
    try:
        public_address(name, allow_loopback=loopback_allowed())
    except NonPublicAddress:
        return "服务地址不能指向本机、内网或保留地址。"
    except ValueError:
        return None  # a host name: checked again on every call
    return None


def resolve_public(host: str, port: int | None) -> tuple[str, ...]:
    """Every address the host resolves to, all public (loopback only when allowed)."""
    allow = loopback_allowed()
    name = host.strip("[]")
    if name.lower() in LOOPBACK_NAMES:
        if not allow:
            raise NonPublicAddress("Loopback cannot be called")
        return ("127.0.0.1",)
    try:
        return (public_address(name, allow_loopback=allow),)
    except NonPublicAddress:
        raise
    except ValueError:
        pass
    try:
        rows = socket.getaddrinfo(name, port, 0, socket.SOCK_STREAM)
    except OSError as error:
        raise httpx.ConnectError(f"Name resolution failed: {name}") from error
    addresses = tuple(
        dict.fromkeys(public_address(row[4][0], allow_loopback=allow) for row in rows)
    )
    if not addresses:
        raise httpx.ConnectError(f"Name resolution returned no addresses: {name}")
    return addresses


def _pinned(request: httpx.Request, address: str) -> httpx.Request:
    host = request.url.host
    request.url = request.url.copy_with(host=address)
    if request.url.scheme == "https":
        request.extensions = {**request.extensions, "sni_hostname": host}
    return request


def _refused(request, error):
    raise httpx.ConnectError(
        "Outbound address is not public", request=request
    ) from error


class PublicHTTPTransport(httpx.HTTPTransport):
    def __init__(self, *args, pin: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self._pin = pin

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        try:
            addresses = resolve_public(request.url.host, request.url.port)
        except NonPublicAddress as error:
            _refused(request, error)
        if self._pin:
            request = _pinned(request, addresses[0])
        return super().handle_request(request)


class PublicAsyncHTTPTransport(httpx.AsyncHTTPTransport):
    def __init__(self, *args, pin: bool = True, **kwargs):
        super().__init__(*args, **kwargs)
        self._pin = pin

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        try:
            addresses = await asyncio.to_thread(
                resolve_public, request.url.host, request.url.port
            )
        except NonPublicAddress as error:
            _refused(request, error)
        if self._pin:
            request = _pinned(request, addresses[0])
        return await super().handle_async_request(request)

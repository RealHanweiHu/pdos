"""D884: tenant-configured outbound calls reach public addresses only."""

import socket

import httpx
import pytest

from pdos_next.core import egress_address as egress

PRIVATE = (
    "127.0.0.1",
    "10.0.0.5",
    "172.16.3.4",
    "192.168.1.10",
    "100.100.100.200",  # Alibaba Cloud metadata (shared address space)
    "169.254.169.254",  # link-local metadata
    "0.0.0.0",
    "::1",
    "fd00::1",
    "::ffff:10.0.0.5",  # IPv4-mapped private
)


@pytest.fixture(autouse=True)
def no_loopback(monkeypatch):
    monkeypatch.delenv("PDOS_EGRESS_ALLOW_LOOPBACK", raising=False)


@pytest.mark.parametrize("address", PRIVATE)
def test_private_reserved_and_loopback_addresses_are_refused(address):
    with pytest.raises(egress.NonPublicAddress):
        egress.public_address(address)
    assert egress.literal_host_problem(address)


@pytest.mark.parametrize("host", ["localhost", "LOCALHOST", "api.localhost", "[::1]"])
def test_loopback_names_are_refused_when_saving(host):
    assert egress.literal_host_problem(host)


def test_public_literals_and_host_names_pass_the_save_check():
    assert egress.public_address("8.8.8.8") == "8.8.8.8"
    assert egress.literal_host_problem("8.8.8.8") is None
    # A name is resolved and checked on every call, not when saving.
    assert egress.literal_host_problem("api.minimax.cn") is None


def test_loopback_is_admitted_only_by_the_explicit_switch(monkeypatch):
    monkeypatch.setenv("PDOS_EGRESS_ALLOW_LOOPBACK", "1")
    assert egress.literal_host_problem("127.0.0.1") is None
    assert egress.literal_host_problem("localhost") is None
    # The switch is about this machine only; the private network stays closed.
    assert egress.literal_host_problem("10.0.0.5")
    assert egress.literal_host_problem("100.100.100.200")


def _answer(monkeypatch, *addresses):
    def getaddrinfo(host, port, *_):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (a, port or 443)) for a in addresses]

    monkeypatch.setattr(egress.socket, "getaddrinfo", getaddrinfo)


def test_a_name_resolving_to_any_private_address_is_refused(monkeypatch):
    _answer(monkeypatch, "8.8.8.8", "10.0.0.5")
    with pytest.raises(egress.NonPublicAddress):
        egress.resolve_public("rebind.example", 443)


def test_the_transport_connects_to_the_checked_address_with_the_configured_tls_name(monkeypatch):
    _answer(monkeypatch, "8.8.4.4")
    seen = {}

    def sent(self, request):
        seen["url"], seen["host"] = str(request.url), request.headers["host"]
        seen["sni"] = request.extensions.get("sni_hostname")
        return httpx.Response(200, json={"ok": True})

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", sent)
    with httpx.Client(transport=egress.PublicHTTPTransport()) as client:
        assert client.post("https://api.provider.example/v1/chat", json={}).status_code == 200
    assert seen == {
        "url": "https://8.8.4.4/v1/chat",
        "host": "api.provider.example",
        "sni": "api.provider.example",
    }


def test_the_transport_refuses_metadata_and_never_sends(monkeypatch):
    called = []
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", lambda *a: called.append(a))
    with httpx.Client(transport=egress.PublicHTTPTransport()) as client:
        with pytest.raises(httpx.ConnectError):
            client.get("http://100.100.100.200/latest/meta-data/")
        _answer(monkeypatch, "127.0.0.1")
        with pytest.raises(httpx.ConnectError):
            client.get("https://points-at-temporal.example:7233/")
    assert called == []


def test_a_proxied_transport_checks_the_answer_but_does_not_pin(monkeypatch):
    _answer(monkeypatch, "8.8.4.4")
    seen = {}

    def sent(self, request):
        seen["url"] = str(request.url)
        return httpx.Response(204)

    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", sent)
    with httpx.Client(transport=egress.PublicHTTPTransport(pin=False)) as client:
        client.get("https://api.provider.example/v1/models")
    assert seen["url"] == "https://api.provider.example/v1/models"
    _answer(monkeypatch, "192.168.0.9")
    with httpx.Client(transport=egress.PublicHTTPTransport(pin=False)) as client:
        with pytest.raises(httpx.ConnectError):
            client.get("https://api.provider.example/v1/models")


def test_mcp_connector_endpoints_on_this_machine_or_network_are_refused():
    from pdos_next.agent.subtasks.mcp_management import AllowConnector

    for endpoint in ("http://127.0.0.1:8888/mcp", "http://100.100.100.200/", "https://10.1.2.3/mcp"):
        with pytest.raises(ValueError, match="本机"):
            AllowConnector.endpoint_url(endpoint)
    assert AllowConnector.endpoint_url("https://mcp.vendor.example/mcp") == (
        "https://mcp.vendor.example/mcp"
    )

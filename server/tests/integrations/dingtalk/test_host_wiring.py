"""Offline tests for D64 DingTalk host configuration and OfficialAdapter runtime assembly."""

from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.agent.model_configuration.host import TenantRuntime
from pdos_next.errors import DomainError
from pdos_next.integrations.dingtalk.host import (
    DingTalkConfiguration,
    build_runtime,
    close_runtime,
    configure_from_host,
)
from pdos_next.integrations.dingtalk.official import OfficialAdapter
from tests.agent.model_configuration.test_host_runtime import document, write_config


@pytest.mark.parametrize(
    "public_base_url,redirect_uri",
    [
        ("http://pdos.example.com", "https://pdos.example.com/?dingtalk_callback=1"),
        ("https://pdos.example.com", "http://pdos.example.com/?dingtalk_callback=1"),
        ("https://pdos.example.com", "https://evil.example.com/?dingtalk_callback=1"),
        ("https://user:pass@pdos.example.com", "https://pdos.example.com/cb"),
        ("https://pdos.example.com?a=1", "https://pdos.example.com/cb"),
        ("https://pdos.example.com", "https://pdos.example.com/cb#frag"),
    ],
)
def test_dingtalk_configuration_requires_same_origin_credential_free_https(
    public_base_url, redirect_uri
):
    with pytest.raises(ValueError):
        DingTalkConfiguration(public_base_url=public_base_url, redirect_uri=redirect_uri)


def test_build_runtime_wires_official_adapter_and_egress_proxy(tmp_path):
    doc = document(uuid4())
    doc["dingtalk"] = {
        "public_base_url": "https://pdos.example.com/",
        "redirect_uri": "https://pdos.example.com/?area=settings&dingtalk_callback=1",
        "timeout_seconds": 6.0,
    }
    doc["egress"] = [{"host": "api.dingtalk.com", "proxy": "http://127.0.0.1:8118"}]
    fake_kms = SimpleNamespace(tag="kms-instance")
    host = TenantRuntime(
        write_config(tmp_path / "host.json", doc),
        kms_factory=lambda _region, _endpoint: fake_kms,
    )
    runtime = build_runtime(host)
    assert runtime is not None
    try:
        assert runtime.kms is fake_kms
        assert runtime.public_base_url == "https://pdos.example.com"
        assert isinstance(runtime.adapter, OfficialAdapter)
        assert runtime.adapter.redirect_uri == (
            "https://pdos.example.com/?area=settings&dingtalk_callback=1"
        )
        assert runtime.adapter.client._trust_env is False
        assert runtime.adapter.client.follow_redirects is False
    finally:
        close_runtime(runtime)
    assert runtime.adapter.client.is_closed


def test_configure_from_host_attaches_and_keeps_missing_or_invalid_non_fatal(
    tmp_path, monkeypatch
):
    doc = document(uuid4())
    doc["dingtalk"] = {
        "public_base_url": "https://pdos.example.com",
        "redirect_uri": "https://pdos.example.com/?area=settings&dingtalk_callback=1",
    }
    path = write_config(tmp_path / "host.json", doc)
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(path))

    engine = SimpleNamespace()
    runtime, owned = configure_from_host(engine)
    assert owned is True and runtime is not None
    assert engine._pdos_dingtalk is runtime
    close_runtime(runtime)

    # Explicit injection takes precedence and is not owned by host loader.
    sentinel = SimpleNamespace(adapter=None, kms=None, public_base_url="https://x.invalid")
    engine2 = SimpleNamespace()
    runtime2, owned2 = configure_from_host(engine2, runtime=sentinel)
    assert runtime2 is sentinel and owned2 is False
    assert engine2._pdos_dingtalk is sentinel

    # Malformed host config must not crash unrelated business APIs.
    bad = tmp_path / "bad.json"
    bad.write_text("{not-json")
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(bad))
    engine3 = SimpleNamespace()
    runtime3, owned3 = configure_from_host(engine3)
    assert runtime3 is None and owned3 is False
    assert not hasattr(engine3, "_pdos_dingtalk")


def test_host_configuration_rejects_mismatched_dingtalk_origin(tmp_path):
    doc = document(uuid4())
    doc["dingtalk"] = {
        "public_base_url": "https://pdos.example.com",
        "redirect_uri": "https://other.example.com/callback",
    }
    host = TenantRuntime(write_config(tmp_path / "host.json", doc))
    with pytest.raises(DomainError) as exc:
        host.configuration()
    assert exc.value.code == "SOURCE_UNAVAILABLE"

"""Server-owned DingTalk host configuration and OfficialAdapter runtime assembly (D64)."""

import os
from urllib.parse import urlsplit

import httpx
from pydantic import Field, model_validator

from pdos_next.errors import DomainError
from pdos_next.schemas.model_configuration.dto import ClosedDTO

from .official import OfficialAdapter
from .ports import ChannelRuntime
from .runtime import configure


def _exact_https_origin(value: str, label: str):
    parsed = urlsplit(value)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
    ):
        raise ValueError(f"{label} must be an explicit credential-free HTTPS URL")
    return parsed


class DingTalkConfiguration(ClosedDTO):
    """Non-secret DingTalk host binding; appSecret stays in KMS/Keychain via secret_arn."""

    public_base_url: str = Field(min_length=1, max_length=500)
    redirect_uri: str = Field(min_length=1, max_length=1000)
    timeout_seconds: float = Field(default=8.0, ge=1.0, le=30.0)

    @model_validator(mode="after")
    def same_https_origin(self):
        base = _exact_https_origin(self.public_base_url, "DingTalk public_base_url")
        if base.query:
            raise ValueError("DingTalk public_base_url must not include query parameters")
        callback = _exact_https_origin(self.redirect_uri, "DingTalk redirect_uri")
        if (base.scheme, base.netloc.lower()) != (callback.scheme, callback.netloc.lower()):
            raise ValueError("DingTalk redirect_uri must share the exact HTTPS origin")
        return self


def build_runtime(host) -> ChannelRuntime | None:
    """Assemble OfficialAdapter from a validated TenantRuntime; None when unconfigured."""
    try:
        config = host.configuration()
    except DomainError:
        return None
    dt = config.dingtalk
    if dt is None:
        return None
    proxy = host.egress_for("https://api.dingtalk.com")
    client_kwargs = {
        "trust_env": False,
        "follow_redirects": False,
        "timeout": dt.timeout_seconds,
    }
    if proxy:
        client_kwargs["proxy"] = proxy
    client = httpx.Client(**client_kwargs)
    adapter = OfficialAdapter(client, dt.redirect_uri)
    return ChannelRuntime(
        kms=host.kms(config),
        adapter=adapter,
        public_base_url=dt.public_base_url.rstrip("/"),
    )


def configured_runtime(path: str | None = None) -> ChannelRuntime | None:
    """Load OfficialAdapter runtime from PDOS_TENANT_RUNTIME_CONFIG when present."""
    target = path or os.environ.get("PDOS_TENANT_RUNTIME_CONFIG")
    if not target:
        return None
    from pdos_next.agent.model_configuration.host import TenantRuntime
    from pdos_next.agent.model_configuration.local_kms import factory_for

    return build_runtime(TenantRuntime(target, kms_factory=factory_for))


def close_runtime(runtime: ChannelRuntime | None) -> None:
    if runtime is None:
        return
    client = getattr(getattr(runtime, "adapter", None), "client", None)
    if callable(getattr(client, "close", None)):
        client.close()


def configure_from_host(
    engine, *, runtime: ChannelRuntime | None = None
) -> tuple[ChannelRuntime | None, bool]:
    """Attach explicit or host-configured DingTalk runtime to engine.

    Returns (runtime, owned) so callers close only HTTP clients they created.
    """
    if runtime is not None:
        configure(engine, runtime)
        return runtime, False
    resolved = configured_runtime()
    if resolved is not None:
        configure(engine, resolved)
        return resolved, True
    return None, False

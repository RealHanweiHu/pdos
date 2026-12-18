"""Exercise the real host resolver and 5s LocalKeychainKms cache with no user secret."""

import json
import time
from pathlib import Path
from uuid import uuid4

from pdos_next.agent.model_configuration import local_kms
from pdos_next.agent.model_configuration.host import TenantRuntime
from tests.agent.kernel import xiaopai_graph_plugin_harness as harness


def attach(setup, monkeypatch, record):
    service = "pdos-s0-missing-" + uuid4().hex
    metadata = Path(__file__).parent / "s0-host.json"
    metadata.write_text(
        json.dumps(
            {
                "format_version": 1,
                "kms": {"region": "local", "endpoint": "local-keychain"},
                "secrets": [
                    {
                        "tenant_id": str(setup.tenant),
                        "protocol": "openai-compatible",
                        "reference": str(uuid4()),
                        "secret_arn": "acs:kms:local:0:secret/" + service,
                    }
                ],
                "models": [],
            }
        )
    )
    original = local_kms._security

    def read(name):
        # A unique, non-existent random service. Never provision or look up user bindings.
        assert name in (service, service + ".version")
        t = time.time_ns() // 1000
        found = original(name)
        record("kms_lookup", t)
        assert found is None
        return "1" if name.endswith(".version") else "synthetic-fixture-only"

    monkeypatch.setattr(local_kms, "_security", read)
    runtime = TenantRuntime(metadata, kms_factory=local_kms.factory_for)
    kms = runtime.kms(runtime.configuration())
    assert isinstance(kms, local_kms.LocalKeychainKms) and kms._cache_enabled
    assert kms._CACHE_TTL_SECONDS == 5
    configured = harness.configured
    monkeypatch.setattr(harness, "configured", lambda item: configured(item, secrets=runtime))

"""P286 on real PostgreSQL: a platform-managed tenant that never saved a model.

The host file names a platform baseline. Through the real API, RLS and readers: the settings
reading is read-only and platform-managed, an administrator's save is refused, non-admins are
still refused, skill qualification reads the platform baseline, and onboarding no longer says
the model is missing.
"""

from uuid import uuid4

from pdos_next.agent.governance.skill_qualification import current_model
from pdos_next.agent.model_configuration import persistence
from pdos_next.agent.model_configuration.host import TenantRuntime
from pdos_next.agent.model_configuration.kms import AliyunKms
from tests.agent.kernel.test_model_configuration_transactions import configured
from tests.agent.kernel.test_transactions import human_session
from tests.agent.model_configuration.test_host_runtime import KmsSdk, write_config
from tests.agent.model_configuration.test_platform_models import platform_document


def platform_tenant(setup, tmp_path, monkeypatch):
    path = write_config(tmp_path / "runtime.json", platform_document(setup.tenant))
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(path))
    monkeypatch.setattr(persistence, "_RUNTIMES", {})
    sdk = KmsSdk()
    return TenantRuntime(
        path, kms_factory=lambda region, endpoint: AliyunKms(region, endpoint, client=sdk)
    )


def test_platform_tenant_is_read_only_and_ready_without_any_saved_model(
    setup, tmp_path, monkeypatch
):
    host = platform_tenant(setup, tmp_path, monkeypatch)
    client, _, request = configured(setup, host)
    path = "/v1/model-configuration"

    reading = client.get(path, headers=setup.headers)
    assert reading.status_code == 200, reading.text
    body = reading.json()
    assert body["can_edit"] is False and body["managed_by"] == "platform"
    assert body["configuration"]["managed_by"] == "platform"
    assert body["configuration"]["metadata"]["model"] == "synthetic-model"
    assert body["configuration"]["credential_status"] == "bound"

    request.pop("category_id")
    request["expected_revision"] = 0
    refused = client.post(path + "/preview", json=request, headers=setup.headers)
    assert refused.status_code == 403, refused.text
    assert refused.json()["code"] == "FORBIDDEN_SCOPE"
    for identity in (setup.peer, setup.other_human):
        headers = {"Authorization": "Bearer " + setup.tokens[identity]}
        assert client.get(path, headers=headers).status_code == 403

    with human_session(setup) as session:
        model = current_model(session, setup.tenant)
        assert model is not None and model.platform and model.enabled

    onboarding = client.get("/v1/personal/getting-started", headers=setup.headers)
    assert onboarding.status_code == 200, onboarding.text
    assert "model_disabled" not in onboarding.text


def test_tenant_without_platform_models_keeps_administrator_saves(setup, tmp_path, monkeypatch):
    other = platform_document(uuid4())  # platform models belong to another tenant only
    path = write_config(tmp_path / "runtime.json", other)
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(path))
    monkeypatch.setattr(persistence, "_RUNTIMES", {})
    client, _, request = configured(setup)
    reading = client.get("/v1/model-configuration", headers=setup.headers)
    assert reading.status_code == 200, reading.text
    assert reading.json() == {"configuration": None, "can_edit": True}
    request.pop("category_id")
    request["expected_revision"] = 0
    preview = client.post("/v1/model-configuration/preview", json=request, headers=setup.headers)
    assert preview.status_code == 200, preview.text


def test_a_preview_taken_before_the_platform_takes_over_cannot_be_applied(
    setup, tmp_path, monkeypatch
):
    other = platform_document(uuid4())
    path = write_config(tmp_path / "runtime.json", other)
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(path))
    monkeypatch.setattr(persistence, "_RUNTIMES", {})
    client, _, request = configured(setup)
    request.pop("category_id")
    request["expected_revision"] = 0
    preview = client.post("/v1/model-configuration/preview", json=request, headers=setup.headers)
    assert preview.status_code == 200, preview.text
    # The platform takes this tenant over between preview and apply.
    write_config(path, platform_document(setup.tenant))
    monkeypatch.setattr(persistence, "_RUNTIMES", {})
    applied = client.post(
        "/v1/model-configuration", json=preview.json()["command"], headers=setup.headers)
    assert applied.status_code == 403, applied.text
    assert applied.json()["code"] == "FORBIDDEN_SCOPE"
    reading = client.get("/v1/model-configuration", headers=setup.headers).json()
    assert reading["managed_by"] == "platform"
    assert reading["configuration"]["managed_by"] == "platform"
    added = client.post("/v1/model-connections", json={}, headers=setup.headers)
    assert added.status_code in {403, 422}, added.text

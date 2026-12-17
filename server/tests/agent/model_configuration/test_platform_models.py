"""P286: tenant models configured by the platform in the host file, never confirmed by a person."""

import json
from copy import deepcopy
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.agent.model_configuration import persistence
from pdos_next.agent.model_configuration.host import HostConfiguration
from pdos_next.agent.model_configuration.persistence import (
    SessionConfigurationStore,
    evaluated_version,
    platform_baseline,
    platform_versions,
)
from pdos_next.agent.model_configuration.service import (
    ConfigurationVersion,
    digest,
    platform_version,
    refuse_platform_managed,
    secret_digest,
)
from pdos_next.errors import DomainError
from pdos_next.schemas.model_configuration import ModelMetadata
from tests.agent.model_configuration.test_host_runtime import document, write_config


def platform_document(tenant):
    value = document(tenant)
    flash = deepcopy(value["models"][0])
    maximum = {**deepcopy(flash), "model": "synthetic-max", "model_version": "synthetic-max@1",
               "tier": "reasoning"}
    value["models"] = [flash, maximum]
    meta = {k: flash[k] for k in ["protocol", "base_url", "model", "model_version"]}
    value["platform_models"] = [
        {"tenant_id": str(tenant), "key": "flash", "baseline": True,
         "metadata": {**meta, "openai_reasoning_effort": "low"}},
        {"tenant_id": str(tenant), "key": "max",
         "metadata": {**meta, "model": "synthetic-max", "model_version": "synthetic-max@1"}},
    ]
    return value


def parse(value):
    return HostConfiguration.model_validate_json(json.dumps(value))


@pytest.fixture
def host_file(tmp_path, monkeypatch):
    tenant = uuid4()
    path = write_config(tmp_path / "runtime.json", platform_document(tenant))
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(path))
    monkeypatch.setattr(persistence, "_RUNTIMES", {})
    return tenant, path


def test_platform_models_must_be_priced_whitelisted_and_keyed_once():
    tenant = uuid4()
    parse(platform_document(tenant))

    unknown = platform_document(tenant)
    unknown["platform_models"][1]["metadata"]["model"] = "not-whitelisted"
    with pytest.raises(ValidationError, match="priced whitelist"):
        parse(unknown)

    other_tenant = platform_document(tenant)
    other_tenant["platform_models"][1]["tenant_id"] = str(uuid4())
    with pytest.raises(ValidationError, match="priced whitelist"):
        parse(other_tenant)

    twice = platform_document(tenant)
    twice["platform_models"][1]["key"] = "flash"
    with pytest.raises(ValidationError, match="unique per tenant"):
        parse(twice)

    two_baselines = platform_document(tenant)
    two_baselines["platform_models"][1]["baseline"] = True
    with pytest.raises(ValidationError, match="at most one platform baseline"):
        parse(two_baselines)

    no_secret = platform_document(tenant)
    no_secret["secrets"] = []
    with pytest.raises(ValidationError, match="priced whitelist"):
        parse(no_secret)


def test_platform_versions_are_deterministic_and_never_collide_with_tenant_versions():
    tenant = uuid4()
    config = parse(platform_document(tenant))
    first = config.platform_versions(tenant)
    again = parse(platform_document(tenant)).platform_versions(tenant)
    assert [(b, v.id, v.binding_digest) for b, v in first] == [
        (b, v.id, v.binding_digest) for b, v in again
    ]
    (baseline, flash), (is_baseline, maximum) = first
    assert baseline and not is_baseline and flash.platform and flash.secret is None
    assert flash.id != maximum.id and flash.binding_digest != maximum.binding_digest
    assert flash.metadata.openai_reasoning_effort == "low"
    assert config.platform_versions(uuid4()) == []

    # Same fields as a tenant-confirmed version: the platform source changes the digest.
    tenant_copy = ConfigurationVersion(
        tenant_id=flash.tenant_id, id=flash.id, revision=flash.revision,
        metadata=flash.metadata, enabled=True, created_by=uuid4(),
        created_at=flash.created_at, secret=None,
    )
    assert tenant_copy.binding_digest != flash.binding_digest
    # Existing tenant-confirmed digests are unchanged by P286 (no "source" key for them).
    assert tenant_copy.binding_digest == digest({
        "tenant": str(flash.tenant_id), "id": str(flash.id), "revision": flash.revision,
        "metadata": flash.metadata.binding_metadata(), "enabled": True,
        "secret": secret_digest(None),
    })


class Visible:
    """A caller whose RLS scope sees the tenant's model head (revision 0: nothing saved)."""

    def __init__(self, visible=True):
        self.visible = visible

    def scalar(self, statement):
        if not self.visible:
            return None
        if "tenant_id" in str(statement).split("FROM")[0] and "revision" not in str(
            statement
        ).split("FROM")[0]:
            return uuid4()
        return SimpleNamespace(revision=0)

    def get(self, *_):
        return None


def test_store_and_candidates_read_the_platform_models_without_a_database_row(host_file):
    tenant, _ = host_file
    baseline = SessionConfigurationStore(Visible()).current(tenant)
    assert baseline is not None and baseline.platform and baseline.created_by is None
    assert baseline.metadata.model == "synthetic-model"
    assert platform_baseline(tenant) == baseline

    _, maximum = platform_versions(tenant)[1]
    choice = SimpleNamespace(configuration_id=maximum.id, candidate_digest=maximum.binding_digest)
    assert evaluated_version(Visible(), tenant, choice) == maximum
    stale = SimpleNamespace(configuration_id=maximum.id, candidate_digest="0" * 64)
    assert evaluated_version(Visible(), tenant, stale) is None
    unknown = SimpleNamespace(configuration_id=uuid4(), candidate_digest=maximum.binding_digest)
    assert evaluated_version(Visible(), tenant, unknown) is None


def test_a_caller_whose_scope_cannot_see_the_tenant_gets_no_platform_model(host_file):
    tenant, _ = host_file
    with pytest.raises(DomainError) as refused:
        SessionConfigurationStore(Visible(False)).current(tenant)
    assert refused.value.reason == "MODEL_CONFIGURATION_STORAGE_NOT_PROVISIONED"
    _, maximum = platform_versions(tenant)[1]
    choice = SimpleNamespace(configuration_id=maximum.id, candidate_digest=maximum.binding_digest)
    assert evaluated_version(Visible(False), tenant, choice) is None


def test_unreadable_host_fails_closed_and_no_host_means_none(tmp_path, monkeypatch):
    monkeypatch.setattr(persistence, "_RUNTIMES", {})
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(tmp_path / "missing.json"))
    tenant = uuid4()
    with pytest.raises(DomainError) as refused:
        platform_versions(tenant)
    assert refused.value.code == "SOURCE_UNAVAILABLE"
    monkeypatch.delenv("PDOS_TENANT_RUNTIME_CONFIG")
    assert platform_versions(tenant) == [] and platform_baseline(tenant) is None


def test_disabled_baseline_pauses_the_tenant_and_still_blocks_administrator_saves(
    tmp_path, monkeypatch
):
    tenant = uuid4()
    value = platform_document(tenant)
    value["platform_models"][0]["enabled"] = False
    monkeypatch.setattr(persistence, "_RUNTIMES", {})
    monkeypatch.setenv(
        "PDOS_TENANT_RUNTIME_CONFIG", str(write_config(tmp_path / "runtime.json", value)))
    baseline = SessionConfigurationStore(Visible()).current(tenant)
    assert baseline.platform and baseline.enabled is False
    with pytest.raises(DomainError) as refused:
        refuse_platform_managed(tenant)
    assert refused.value.reason == "MODEL_CONFIGURATION_PLATFORM_MANAGED"
    refuse_platform_managed(uuid4())  # another tenant keeps administrator saves


def test_connections_limits_and_routes_are_checked_against_platform_models():
    tenant = uuid4()
    connection = platform_document(tenant)
    connection["platform_models"][0]["metadata"]["connection_id"] = str(uuid4())
    with pytest.raises(ValidationError, match="not managed connections"):
        parse(connection)

    limits = platform_document(tenant)
    limits["platform_models"][0]["metadata"]["max_output_tokens"] = 1024
    with pytest.raises(ValidationError, match="limits must equal"):
        parse(limits)

    config = parse(platform_document(tenant))
    (_, flash), (_, maximum) = config.platform_versions(tenant)
    route = {"tenant_id": str(tenant), "main_digest": flash.binding_digest,
             "configuration_id": str(maximum.id), "candidate_digest": maximum.binding_digest,
             "evaluation_ref": "synthetic", "scores": {"case": [0.5, 1.0]}, "tier": "reasoning"}
    routed = platform_document(tenant)
    routed["task_models"] = [route]
    parse(routed)

    for change, message in [
        ({"main_digest": "a" * 64}, "must use its baseline"),
        ({"candidate_digest": "b" * 64}, "current, enabled platform candidate"),
    ]:
        wrong = platform_document(tenant)
        wrong["task_models"] = [{**route, **change}]
        with pytest.raises(ValidationError, match=message):
            parse(wrong)


def test_platform_metadata_round_trips_the_registered_model_fields():
    tenant = uuid4()
    entry = parse(platform_document(tenant)).platform_models[0]
    version = platform_version(entry)
    assert ModelMetadata.model_validate(version.metadata.model_dump()) == version.metadata
    assert version.provider_version.startswith(f"mc:{version.id}:1:")


def test_platform_managed_refusal_uses_a_public_error_category(host_file):
    from pdos_next.core.error_catalog import CATEGORIES, REASONS

    tenant, _ = host_file
    with pytest.raises(DomainError) as refused:
        refuse_platform_managed(tenant)
    assert refused.value.code == "FORBIDDEN_SCOPE" and refused.value.status == 403
    assert set(REASONS.values()) <= CATEGORIES


def _routed(tenant, **changes):
    value = platform_document(tenant)
    config = parse(value)
    (_, flash), (_, maximum) = config.platform_versions(tenant)
    route = {"tenant_id": str(tenant), "main_digest": flash.binding_digest,
             "configuration_id": str(maximum.id), "candidate_digest": maximum.binding_digest,
             "evaluation_ref": "synthetic", "scores": {"case": [0.5, 1.0]}, "tier": "reasoning"}
    value["task_models"] = [route]
    for change in changes.values():
        change(value, flash, maximum)
    return value


def test_pausing_a_routed_baseline_keeps_the_host_file_valid():
    tenant = uuid4()

    def pause(value, *_):
        value["platform_models"][0]["enabled"] = False

    config = parse(_routed(tenant, pause=pause))
    baseline = next(v for b, v in config.platform_versions(tenant) if b)
    assert baseline.enabled is False


def test_subtasks_may_chain_from_a_routed_candidate_but_not_cross_tenants():
    tenant = uuid4()

    def subtask(value, flash, maximum):
        value["subtask_models"] = [{
            "tenant_id": str(tenant), "main_digest": maximum.binding_digest,
            "configuration_id": str(flash.id), "candidate_digest": flash.binding_digest,
            "evaluation_ref": "synthetic", "scores": {"case": [0.5, 1.0]},
            "isolation": "research", "tier": "fast",
            "prompt_digest": "c" * 64, "tool_definitions_digest": "d" * 64,
            "output_schema_digest": "e" * 64,
        }]

    parse(_routed(tenant, subtask=subtask))

    def subtask_then_pause(value, flash, maximum):
        subtask(value, flash, maximum)
        value["platform_models"][0]["enabled"] = False

    parse(_routed(tenant, chained=subtask_then_pause))  # pausing keeps the file valid

    other = uuid4()

    def cross_tenant(value, flash, maximum):
        value["task_models"][0]["tenant_id"] = str(other)

    with pytest.raises(ValidationError, match="another tenant"):
        parse(_routed(tenant, cross=cross_tenant))

    def disabled_candidate(value, *_):
        value["platform_models"][1]["enabled"] = False

    with pytest.raises(ValidationError, match="current, enabled platform candidate"):
        parse(_routed(tenant, disabled=disabled_candidate))


def test_failover_to_platform_and_limit_mismatch_are_refused():
    tenant = uuid4()

    def failover(value, flash, maximum):
        value["failover_routes"] = [{
            "tenant_id": str(tenant), "tier": "standard", "primary_digest": flash.binding_digest,
            "fallback_configuration_id": str(maximum.id),
            "fallback_digest": maximum.binding_digest,
        }]

    with pytest.raises(ValidationError, match="Failover to platform"):
        parse(_routed(tenant, failover=failover))

    window = platform_document(tenant)
    window["platform_models"][0]["metadata"]["context_window_tokens"] = 4096
    with pytest.raises(ValidationError, match="limits must equal"):
        parse(window)
    round_trip = parse(platform_document(tenant))
    assert HostConfiguration.model_validate_json(round_trip.model_dump_json()) == round_trip

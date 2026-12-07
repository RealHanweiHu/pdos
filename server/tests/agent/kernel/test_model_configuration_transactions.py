"""Actual shared schema, authenticated COMMON save and default runtime route."""

from dataclasses import replace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap, RuntimePorts
from pdos_next.agent.model_configuration.persistence import (
    ModelConfigurationHead,
    ModelConfigurationVersion,
)
from pdos_next.agent.model_configuration.ports import SecretBinding, SecretMaterial
from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.api import create_app
from pdos_next.core.models import Audit, Confirmation, Outbox, Receipt
from pdos_next.errors import DomainError
from pdos_next.schemas.model_configuration import ModelMetadata
from tests.agent.kernel.test_transactions import human_session, run


class SyntheticSecrets:
    def __init__(self, tenant):
        self.binding = SecretBinding(tenant, uuid4(), uuid4(), "openai-compatible", True)

    def current(self, tenant, protocol):
        return (
            self.binding
            if (tenant, protocol) == (self.binding.tenant_id, self.binding.protocol)
            else None
        )

    def resolve(self, binding):
        return SecretMaterial(binding, SecretStr("synthetic-fixture-only"))


def configured(setup, secrets=None):
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human))
    if secrets is None:
        secrets = SyntheticSecrets(setup.tenant)
    ports = RuntimePorts(secrets=secrets)
    client = TestClient(create_app(setup.engine, setup.auth, agent_runtime_ports=ports))
    command = {
        "command_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "operation": "model.configuration.save",
        "category_id": str(setup.category),
        "expected_revision": 1,
        "product_id": None,
        "source_read_set": [],
        "payload": {
            "expected_revision": 0,
            "enabled": True,
            "metadata": ModelMetadata(
                protocol="openai-compatible",
                base_url="https://synthetic.invalid/v1",
                model="synthetic-model",
                model_version="synthetic@1",
            ).model_dump(mode="json"),
        },
    }
    return client, ports, command


def submit(setup, client, command, *, preview=True):
    path = f"/v1/categories/{setup.category}/commands"
    if preview:
        response = client.post(path + "/preview", json=command, headers=setup.headers)
        assert response.status_code == 200, response.text
        command = response.json()["command"]
    return client.post(path, json=command, headers=setup.headers), command


@pytest.mark.parametrize("compatibility", [
    {}, {"context_window_tokens": 200000},
    {"openai_response_mode": "tools", "streaming": False},
    {"openai_response_mode": "json_object", "streaming": True},
])
def test_actual_configuration_save_recovery_and_default_agent_route(setup, compatibility):
    client, ports, command = configured(setup)
    command["payload"]["metadata"].update(compatibility)
    path = f"/v1/categories/{setup.category}/model-configuration"
    empty = client.get(path, headers=setup.headers)
    assert empty.status_code == 200 and empty.json()["configuration"] is None
    with human_session(setup) as s:
        assert s.get(ModelConfigurationHead, setup.tenant).revision == 0
    result, prepared = submit(setup, client, command)
    assert result.status_code == 200, result.text
    assert result.json()["result"]["requires_requalification"] is True
    saved = client.get(path, headers=setup.headers)
    assert saved.status_code == 200 and saved.json()["configuration"]["revision"] == 1
    for key, value in compatibility.items():
        assert saved.json()["configuration"]["metadata"][key] == value
    assert "synthetic-fixture-only" not in saved.text
    assert "secret_reference" not in saved.text and "secret_version" not in saved.text
    _, scope = run(setup)
    bootstrap = Bootstrap(setup.engine, ports=ports)
    route = bootstrap.route_for(scope)
    assert route.version == "synthetic@1" and route.configuration_digest
    for key, value in compatibility.items():
        assert getattr(route, key) == value
    ports.secrets.binding = replace(ports.secrets.binding, version=uuid4())
    with pytest.raises(DomainError) as failure:
        bootstrap.route_for(scope)
    assert failure.value.code == "SOURCE_UNAVAILABLE"
    # Original completed recovery does not borrow current write/config/secret eligibility.
    replay, _ = submit(setup, client, prepared, preview=False)
    assert replay.status_code == 200 and replay.json() == result.json()
    with Session(setup.admin) as s:
        for table in (ModelConfigurationVersion, Receipt, Audit, Outbox):
            assert (
                s.scalar(
                    select(func.count()).select_from(table).where(table.tenant_id == setup.tenant)
                )
                == 1
            )


def test_configuration_rotation_invalidates_review_and_nonadmin_cannot_save(setup):
    client, ports, command = configured(setup)
    path = f"/v1/categories/{setup.category}/commands"
    preview = client.post(path + "/preview", json=command, headers=setup.headers)
    assert preview.status_code == 200, preview.text
    ports.secrets.binding = replace(ports.secrets.binding, version=uuid4())
    stale = client.post(path, json=preview.json()["command"], headers=setup.headers)
    assert stale.status_code == 409 and stale.json()["code"] == "CONFIRMATION_REQUIRED", stale.text
    assert stale.json()["detail"]["reason"] == "CONFIRMATION_SCOPE_CHANGED"
    denied = client.post(
        path + "/preview",
        json=command,
        headers={"Authorization": "Bearer " + setup.tokens[setup.peer]},
    )
    assert denied.status_code == 403 and denied.json()["code"] == "FORBIDDEN_SCOPE"
    with Session(setup.admin) as s:
        assert s.get(ModelConfigurationHead, setup.tenant).revision == 0
        assert (
            s.scalar(
                select(func.count())
                .select_from(ModelConfigurationVersion)
                .where(ModelConfigurationVersion.tenant_id == setup.tenant)
            )
            == 0
        )
        assert not s.scalar(
            select(Confirmation.consumed).where(Confirmation.tenant_id == setup.tenant)
        )


def test_configuration_receipt_tail_failure_rolls_back_entire_save(setup):
    client, _, command = configured(setup)
    preview = client.post(
        f"/v1/categories/{setup.category}/commands/preview", json=command, headers=setup.headers
    )
    assert preview.status_code == 200, preview.text

    def fail_tail(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO outbox_events"):
            raise RuntimeError("synthetic terminal failure")

    event.listen(setup.engine, "before_cursor_execute", fail_tail)
    try:
        with pytest.raises(RuntimeError, match="synthetic terminal failure"):
            submit(setup, client, preview.json()["command"], preview=False)
    finally:
        event.remove(setup.engine, "before_cursor_execute", fail_tail)
    with Session(setup.admin) as s:
        assert s.get(ModelConfigurationHead, setup.tenant).revision == 0
        assert not s.scalar(
            select(Confirmation.consumed).where(Confirmation.tenant_id == setup.tenant)
        )
        for table in (ModelConfigurationVersion, Receipt, Audit, Outbox):
            assert (
                s.scalar(
                    select(func.count()).select_from(table).where(table.tenant_id == setup.tenant)
                )
                == 0
            )
    result, _ = submit(setup, client, preview.json()["command"], preview=False)
    assert result.status_code == 200, result.text


def test_direct_configuration_dml_cannot_bypass_confirmation_atom(setup):
    client, _, command = configured(setup)
    result, _ = submit(setup, client, command)
    assert result.status_code == 200, result.text
    with pytest.raises(DBAPIError):
        with human_session(setup) as s:
            s.execute(
                text("UPDATE model_configuration_heads SET revision=revision+1 WHERE tenant_id=:t"),
                {"t": setup.tenant},
            )
    with Session(setup.admin) as s:
        assert s.get(ModelConfigurationHead, setup.tenant).revision == 1
        assert not s.scalar(
            text("SELECT has_table_privilege('pdos_agent','model_configuration_versions','INSERT')")
        )


def test_tenant_admin_without_category_switches_model_with_common_proof(setup, tmp_path):
    from datetime import timedelta

    from pdos_next.core.models import Grant, RequestKey, now
    from tests.agent.model_configuration.test_connections import KEY, configured_host
    from tests.agent.model_configuration.test_connections import request as new_connection

    host, _ = configured_host(tmp_path, setup.tenant)
    client, _, request = configured(setup, host)
    with Session(setup.admin) as s, s.begin():
        grant = s.scalar(
            select(Grant).where(
                Grant.category_id == setup.category, Grant.principal_id == setup.human
            )
        )
        grant.expires_at = now() - timedelta(minutes=1)
    assert client.get("/v1/categories", headers=setup.headers).json() == []
    path = "/v1/model-configuration"
    assert client.get(path, headers=setup.headers).json() == {
        "configuration": None,
        "can_edit": True,
    }
    assert client.post(path + "/preview", json=request, headers=setup.headers).status_code == 422
    request.pop("category_id")
    request["expected_revision"] = 0
    for identity in (setup.peer, setup.other_human):
        headers = {"Authorization": "Bearer " + setup.tokens[identity]}
        assert client.get(path, headers=headers).status_code == 403
        assert client.get("/v1/model-connections", headers=headers).status_code == 403
        assert client.post(path + "/preview", json=request, headers=headers).status_code == 403
    connection = new_connection().model_dump(mode="json")
    saved_connection = client.post(
        "/v1/model-connections", json={**connection, "api_key": KEY}, headers=setup.headers
    )
    assert saved_connection.status_code == 200, saved_connection.text
    listed = client.get("/v1/model-connections", headers=setup.headers)
    assert saved_connection.json() in listed.json()["connections"] and KEY not in listed.text
    request["payload"]["metadata"] = saved_connection.json()["metadata"]
    # P241: the tenant administrator's own direct save would confirm in one step; this test
    # follows the shown preview.
    assert (
        client.post(
            path + "/preview",
            json={**request, "operation": "ai.skill.enable"},
            headers=setup.headers,
        ).status_code
        == 422
    )
    prepared = client.post(path + "/preview", json=request, headers=setup.headers)
    assert prepared.status_code == 200, prepared.text
    confirmed = prepared.json()["command"]
    tampered = {**confirmed, "payload": {**confirmed["payload"], "enabled": False}}
    assert client.post(path, json=tampered, headers=setup.headers).status_code == 409
    saved = client.post(path, json=confirmed, headers=setup.headers)
    assert saved.status_code == 200, saved.text
    assert saved.json()["category_id"] is None
    assert client.post(path, json=confirmed, headers=setup.headers).json() == saved.json()
    active = client.get(path, headers=setup.headers).json()["configuration"]
    assert (
        active["revision"] == 1
        and active["metadata"]["connection_id"] == saved_connection.json()["id"]
    )
    assert client.get("/v1/categories", headers=setup.headers).json() == []
    with Session(setup.admin) as s:
        for table in (Confirmation, Receipt, Audit, RequestKey, Outbox):
            row = s.scalars(select(table).where(table.tenant_id == setup.tenant)).one()
            assert row.category_id is None
        assert (
            s.scalar(select(Receipt.confirmation_id).where(Receipt.tenant_id == setup.tenant))
            is not None
        )

    # The dispatcher must be able to consume this real tenant-level event even
    # when the administrator has no readable category.
    from pdos_next.core.dispatch.outbox import acknowledge, claim_events
    from pdos_next.core.models import Inbox

    events = claim_events(setup.dispatch, setup.tenant)
    assert len(events) == 1
    event = events[0]
    assert event.event_type == "model.configuration_saved"
    assert event.category_id is None and event.product_id is None
    assert acknowledge(setup.dispatch, event, ignored=True)
    assert not acknowledge(setup.dispatch, event, ignored=True)
    with Session(setup.admin) as s:
        delivery = s.scalars(select(Inbox).where(Inbox.tenant_id == setup.tenant)).one()
        assert str(delivery.event_id) == event.event_id
        assert delivery.category_id is None and delivery.status == "ignored"

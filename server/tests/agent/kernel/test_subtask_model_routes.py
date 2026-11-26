from copy import deepcopy
from dataclasses import replace
from uuid import uuid4

import pytest
from pdos_agent_runtime.graph import registered_graph_context
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.kernel.prompts import ZH_VERSION, PromptCatalog
from pdos_next.agent.kernel.types import ModelTurn, WireAgentOutput
from pdos_next.agent.model_configuration.host import HostConfiguration, SubtaskModel
from pdos_next.agent.model_configuration.persistence import ModelConfigurationVersion
from pdos_next.agent.session.model_binding import model_facts
from pdos_next.core.service import digest
from pdos_next.errors import DomainError
from pdos_next.providers.types import ProviderUsage
from tests.agent.kernel.test_gateway import Client, turn
from tests.agent.kernel.test_model_configuration_transactions import configured, submit
from tests.agent.kernel.test_transactions import run


@pytest.mark.parametrize("profile", ["assistant_compare", "extract"])
@pytest.mark.parametrize("version", ["1.4.1-plain-answers-draft", ZH_VERSION])
def test_qualified_child_model_and_replay_identity(setup, monkeypatch, version, profile):
    monkeypatch.setattr(PromptCatalog, "active", property(lambda catalog: catalog.version(version)))
    admin, ports, command = configured(setup)
    response, _ = submit(setup, admin, command)
    assert response.status_code == 200
    next_command = deepcopy(command)
    next_command.update(command_id=str(uuid4()), idempotency_key=str(uuid4()))
    next_command["payload"]["expected_revision"] = 1
    next_command["payload"]["metadata"].update(model="large", model_version="large-v1")
    response, _ = submit(setup, admin, next_command)
    assert response.status_code == 200, response.text
    registry = Bootstrap(setup.engine, ports=ports)
    prompt_version = PromptCatalog().active
    evidence_type = prompt_version.evidence_type(registry.catalog, profile)
    system, prompt = (prompt_version.evidence_prompt(evidence_type) if evidence_type else
                 prompt_version.compose(registry.catalog.index))
    schema_digest = digest((evidence_type or WireAgentOutput).model_json_schema())
    tool_digest = digest(registry.registry.definitions(profile))
    with Session(setup.admin) as session:
        small, large = session.scalars(select(ModelConfigurationVersion).where(
            ModelConfigurationVersion.tenant_id == setup.tenant,
        ).order_by(ModelConfigurationVersion.revision)).all()
        choice = SubtaskModel(
            tenant_id=setup.tenant, isolation=profile, main_digest=large.binding_digest,
            configuration_id=small.id, candidate_digest=small.binding_digest,
            prompt_digest=prompt["system_digest"], tool_definitions_digest=tool_digest,
            output_schema_digest=schema_digest, evaluation_ref="synthetic/matched-pair",
            scores={"pressure": (1, 1)},
        )
    config = HostConfiguration(
        format_version=1, kms={"region": "local", "endpoint": "local-keychain"},
        secrets=[], models=[], subtask_models=[choice],
    )
    from pdos_next.agent.model_configuration.host import TenantRuntime

    host = TenantRuntime("unused")
    host.configuration = lambda: config
    ports = replace(ports, subtask_model_for=host.subtask_model_for)
    bootstrap = Bootstrap(setup.engine, ports=ports)
    store, scope = run(setup, token_limit=100000)
    parent_route = bootstrap.route_for(scope)
    child = scope.child(profile)
    assert bootstrap.route_for(scope.child("research")).digest == parent_route.digest
    assert bootstrap.route_for(scope.child("assistant_extract")).digest == parent_route.digest
    child_route = bootstrap.route_for(child)
    assert (parent_route.model, child_route.model) == ("large", "synthetic-model")
    client = Client(lambda _: ModelTurn(usage=ProviderUsage(2, 2)))
    gateway = AgentGateway(store, route_for=bootstrap.route_for, client=client, cost_required=False)
    turn(gateway, scope)
    with pytest.raises(DomainError, match="同题评测"):
        turn(gateway, child)

    def request_child():
        with registered_graph_context("xiaopai"):
            gateway.turn(child, system=system, prompt_identity=prompt,
                         messages=[{"role": "user", "content": "synthetic"}],
                         tools=registry.registry.definitions(child.isolation),
                         output_schema=(evidence_type or WireAgentOutput).model_json_schema())

    request_child()
    request_child()
    turn(gateway, scope)
    assert client.calls == 2
    with store.transaction(scope) as (_, row):
        assert row.versions["model_route_digest"] == parent_route.digest
        facts = model_facts(row.versions, child.isolation)
        assert facts["model_route_digest"] == child_route.digest
    config.subtask_models.clear()
    with pytest.raises(DomainError, match="模型版本"):
        request_child()
    assert client.calls == 2


def test_child_model_cannot_be_selected_after_quality_regression():
    with pytest.raises(ValidationError, match="non-regressing"):
        SubtaskModel(tenant_id=uuid4(), isolation="extract", main_digest="a" * 64,
                     configuration_id=uuid4(), candidate_digest="b" * 64, evaluation_ref="cases",
                     prompt_digest="c" * 64, tool_definitions_digest="d" * 64,
                     output_schema_digest="e" * 64, scores={"quote": (1, 0.5)})

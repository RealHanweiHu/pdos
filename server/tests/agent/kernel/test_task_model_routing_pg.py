"""Admit through HTTP, bind through the worker host, and dispatch only to a local spy."""

from copy import deepcopy
from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pdos_agent_runtime.graph import registered_graph_context
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.governance.gateway import AgentGateway
from pdos_next.agent.governance.management import register_agreement
from pdos_next.agent.kernel import daily_reply
from pdos_next.agent.kernel.bindings import ReadSource
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.agent.model_configuration.host import SubtaskModel, TaskModel, runtime_ports
from pdos_next.agent.model_configuration.kms import AliyunKms
from pdos_next.agent.model_configuration.persistence import ModelConfigurationVersion
from pdos_next.agent.session.model_binding import ModelBinding, capability_tier, model_facts
from pdos_next.agent.session.models import AgentToolCall, ValidationBudget
from pdos_next.agent.session.read_execution import build_read_binding
from pdos_next.api import create_app
from pdos_next.core.service import digest
from pdos_next.errors import DomainError
from pdos_next.providers.types import ProviderUsage
from tests.agent.kernel.test_cost_budget import wallet
from tests.agent.kernel.test_gateway import turn
from tests.agent.kernel.test_model_configuration_transactions import configured, submit
from tests.agent.kernel.test_transactions import agreement, human_session
from tests.agent.model_configuration.test_host_runtime import KmsSdk, document, write_config


def test_admission_dispatch_child_provenance_and_revocation(setup, tmp_path, monkeypatch):
    value = document(setup.tenant)
    source = value["models"][0]
    value["models"] = [
        {**source, "model": name, "model_version": f"{name}@1", "provider": f"{name}-provider",
         "pricing": {**source["pricing"], "input_per_million": price}}
        for name, price in (("quick", "1"), ("normal", "3"), ("deep", "7"))
    ]
    path = write_config(tmp_path / "runtime.json", value)
    monkeypatch.setenv("PDOS_TENANT_RUNTIME_CONFIG", str(path))
    ports = runtime_ports()
    sdk = KmsSdk()
    ports.secrets.kms_factory = lambda *_: AliyunKms("r", "e", client=sdk)
    budget_id = wallet(setup)
    admin, _, command = configured(setup, secrets=ports.secrets)
    for revision, name in enumerate(("quick", "deep", "normal")):
        save = deepcopy(command)
        save.update(command_id=str(uuid4()), idempotency_key=str(uuid4()))
        save["payload"]["expected_revision"] = revision
        save["payload"]["metadata"].update(model=name, model_version=f"{name}@1")
        response, _ = submit(setup, admin, save)
        assert response.status_code == 200, response.text
    worker = Bootstrap(setup.engine, ports=ports)
    research_tools = worker.registry.definitions("research")
    with Session(setup.admin) as session:
        fast, deep, default = session.scalars(select(ModelConfigurationVersion).where(
            ModelConfigurationVersion.tenant_id == setup.tenant
        ).order_by(ModelConfigurationVersion.revision)).all()
        fields = dict(tenant_id=setup.tenant, main_digest=default.binding_digest,
                      evaluation_ref="synthetic/cases", scores={"accuracy": (1, 1)})
        fast_route = TaskModel(**fields, tier="fast", configuration_id=fast.id,
                               candidate_digest=fast.binding_digest)
        deep_route = TaskModel(**fields, tier="reasoning", configuration_id=deep.id,
                               candidate_digest=deep.binding_digest)
        child = SubtaskModel(**{**fields, "main_digest": deep.binding_digest}, tier="fast",
                             isolation="research", configuration_id=fast.id,
                             candidate_digest=fast.binding_digest, prompt_digest=digest("frozen"),
                             tool_definitions_digest=digest(research_tools),
                             output_schema_digest=digest({"type": "object"}))
    value.update(tier_policy={"research": "fast"},
                 task_models=[r.model_dump(mode="json") for r in (fast_route, deep_route)],
                 subtask_models=[child.model_dump(mode="json")])
    write_config(path, value)
    temporal = SimpleNamespace(start=AsyncMock(), signal=AsyncMock(), cancel=AsyncMock())
    http = TestClient(create_app(setup.engine, setup.auth, agent_runtime_ports=ports,
                                 agent_api_ports=worker.api_ports(temporal)))

    def start(goal, key=None):
        response = http.post(f"/v1/categories/{setup.category}/agent-runs",
                             json={"goal": goal, "idempotency_key": key or str(uuid4())},
                             headers=setup.headers)
        assert response.status_code == 202, response.text
        return worker.store.scope(tenant_id=setup.tenant, requester_id=setup.human,
                                  writer_id=setup.agent, category_id=setup.category,
                                  run_id=UUID(response.json()["run_id"]))

    settings = http.get(f"/v1/categories/{setup.category}/model-configuration",
                        headers=setup.headers)
    assert settings.json()["task_models"] == {"fast": "quick", "reasoning": "deep"}
    sent = []

    class Recorder:
        def turn(self, route, **kwargs):
            sent.append(route.model)
            calls = (ToolCall(id="lookup", name="research.search", arguments={"query": "fixture"}),)
            return ModelTurn("12", calls=calls if kwargs["tools"] else (),
                             usage=ProviderUsage(2, 2))

    gateway = AgentGateway(worker.store, route_for=worker.route_for, client=Recorder(),
                           rate_card_for=ports.rate_card_for, provider_for=ports.provider_for)
    quick = start("7+5 等于多少？")
    assert quick.daily_reply
    with registered_graph_context("xiaopai"):
        gateway.turn(quick, system=daily_reply.SYSTEM, tools=[], output_schema=daily_reply.SCHEMA,
                     messages=[{"role": "user", "content": "7+5 等于多少？"}],
                     prompt_identity=daily_reply.IDENTITY)
    turn(gateway, start("整理今天的任务"))
    goal, key = "比较两家供应商方案并推荐", str(uuid4())
    analytical = start(goal, key)
    turn(gateway, analytical)
    research = analytical.child("research")
    with registered_graph_context("xiaopai"):
        response = gateway.turn(research, system="frozen", tools=research_tools,
                                messages=[{"role": "user", "content": "fixture"}],
                                output_schema={"type": "object"})
    with worker.store.transaction(research) as (session, row):
        call = session.get(AgentToolCall, response.ledger_call_id)
        binding = build_read_binding(
            research, row, worker.registry.get("research.search"),
            ReadSource(model_call_id=call.id, response_index=0),
            ModelBinding.model_validate(call.execution_binding), read_kind="ordinary/v1",
        )
    proof_id, _ = worker.store.claim(research, binding.call_key, binding.tool, {"query": "fixture"},
                                     execution_binding=binding.model_dump(mode="json"))
    worker.store.settle(research, proof_id, result={"items": []})
    assert sent == ["quick", "normal", "deep", "quick"]
    assert worker.route_for(analytical.child("assistant_extract")).model == "deep"
    with worker.store.transaction(analytical) as (_, row):
        assert row.versions["task_routing"]["reason"] == "analytical_goal"
        assert row.versions["model_version"] == "deep@1"
        assert model_facts(row.versions, "research")["model_version"] == "quick@1"
        assert capability_tier(row.versions, "assistant_extract") == "reasoning"
    with Session(setup.admin) as session:
        budget = session.get(ValidationBudget, budget_id)
        assert budget.calls == 4 and budget.held_micro_usd == 0 and budget.spent_micro_usd == 88
    value["task_models"].pop()
    write_config(path, value)
    assert start(goal, key).run_id == analytical.run_id
    with pytest.raises(DomainError, match="撤回或变化"):
        turn(gateway, analytical)
    assert len(sent) == 4
    # Both a foreign tenant and another tenant head's evaluation are ineligible.
    value["task_models"].extend([
        {**deep_route.model_dump(mode="json"), "tenant_id": str(uuid4())},
        {**deep_route.model_dump(mode="json"), "main_digest": "f" * 64},
    ])
    write_config(path, value)
    unbound = start(goal)
    value["task_models"].append(deep_route.model_dump(mode="json"))
    write_config(path, value)
    assert worker.route_for(unbound).model == "normal"
    assert worker.route_for(start(goal)).model == "deep"
    with human_session(setup) as session:
        restriction = agreement(setup).model_copy(update={"provider": "deep-provider"})
        register_agreement(session, setup.ctx, restriction)
    with pytest.raises(DomainError, match="资料类别"):
        turn(gateway, start(goal))
    assert len(sent) == 4

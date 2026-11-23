"""Actual HTTP and Temporal LangGraph execution, explicit offline model and test qualification."""

import asyncio
import json
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session
from temporalio.testing import WorkflowEnvironment

from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.governance.qualification_binding import model_identity
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from pdos_next.agent.session.activities import configure_agent_kernel
from pdos_next.agent.session.models import AgentEvent, AgentToolCall, TenantSkillEnablement
from pdos_next.agent.session.temporal_port import TemporalPort, workflow_id
from pdos_next.api import create_app
from pdos_next.core.models import Receipt
from pdos_next.providers.types import ProviderUsage
from tests.agent.kernel.graph_inline import graph_worker
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_model_configuration_transactions import configured, submit
from tests.projects.npi.test_automatic_pg import planning


@pytest.mark.parametrize(
    "qualified,maintenance,g0_event",
    [
        (True, False, False),
        (False, False, False),
        (True, True, False),
        (False, False, True),
    ],
)
def test_real_temporal_npi_qualification_selects_t0_or_one_confirmation(
    setup, monkeypatch, qualified, maintenance, g0_event
):
    management, runtime, configuration = configured(setup)
    project, _, draft = planning(setup, initial=not g0_event)
    if maintenance:
        helper = deepcopy(draft["npi"]["tasks"]["task_evt"])
        helper.update(outcome_keys=[], deliverable="Fixed pump operating conditions")
        draft["npi"]["tasks"]["evt_conditions"] = helper
        draft["schedule"]["tasks"].append(
            {
                "key": "evt_conditions",
                "title": "Fixed operating conditions",
                "discipline": "npi",
            }
        )
        next(row for row in draft["schedule"]["tasks"] if row["key"] == "task_evt")[
            "depends_on"
        ] = ["evt_conditions"]
    f = fixture(setup, project_id=UUID(project.project_id), skill_key="work_management")
    configuration["payload"]["metadata"]["context_window_tokens"] = 200_000
    saved, _ = submit(setup, management, configuration)
    assert saved.status_code == 200, saved.text
    bootstrap = Bootstrap(setup.engine, ports=runtime)
    route = bootstrap.route_for(f.scope)
    with Session(setup.admin) as s, s.begin():
        qualification = s.get(TenantSkillEnablement, f.qualification.id)
        qualification.qualified_model_version = route.version
        qualification.qualified_model_digest = model_identity(route)
        qualification.qualification_revoked = not qualified

    class OfflinePumpPlanner:
        calls = 0

        def close(self):
            pass

        def turn(self, _route, **request):
            from pdos_agent_runtime.graph import in_registered_agent_graph

            assert in_registered_agent_graph()
            self.calls += 1
            replies = [
                json.loads(row["content"]) for row in request["messages"] if row["role"] == "tool"
            ]
            receipts = {row["operation"]: row for row in replies if "operation" in row}
            visible = {item["name"] for item in request["tools"]}
            if self.calls == 1:
                assert "work.task.create" in visible and "work.plan.apply" not in visible
                assert "work_management/组名" in str(request["messages"])
                return ModelTurn(calls=(ToolCall(id="load-plan", name="skill.load",
                                                 arguments={"name": "work_management/plan"}),),
                                 usage=ProviderUsage(30, 10))
            assert "work.plan.apply" in visible and "work.stage.decide" not in visible
            step = self.calls - 1
            if step == 1:
                operation, arguments = (
                    "work.plan.apply",
                    {
                        "project_id": project.project_id,
                        "expected_project_revision": 1 if g0_event else 2,
                        "draft": draft,
                    },
                )
            elif not qualified or step == (9 if maintenance else 7):
                return ModelTurn(
                    usage=ProviderUsage(30, 10),
                    structured={
                        "status": "completed",
                        "summary": "Synthetic pump planning receipts checked",
                        "result": {},
                        "questions": [],
                        "unfinished": [] if qualified else ["等待负责人一次确认计划"],
                    },
                )
            elif step == 2:
                planned = next(
                    row
                    for row in receipts["work.plan.apply"]["result"]["plan_tasks"]
                    if row["key"] == "task_evt"
                )
                operation, arguments = (
                    "work.task.create",
                    {
                        "project_id": project.project_id,
                        "plan_task": {"id": planned["id"], "revision": 2},
                        "title": "Synthetic pump performance verification",
                        "goal": "Versioned pump pressure and flow report",
                        "outcomes": [
                            {
                                "key": "performance_report",
                                "text": "Pump performance",
                                "required": True,
                            }
                        ],
                        "sources": [],
                        "reason": "Checked synthetic pump plan",
                    },
                )
            elif step == 3:
                self.primary_task = receipts["work.task.create"]["result"]["task_id"]
                operation, arguments = (
                    "work.task.assign",
                    {
                        "project_id": project.project_id,
                        "task": {
                            "id": receipts["work.task.create"]["result"]["task_id"],
                            "revision": 1,
                        },
                        "assignee_id": str(setup.peer),
                        "recipient_id": str(setup.human),
                        "sources": [],
                        "reason": "Actual unique project test engineering role",
                    },
                )
            elif step == 4:
                operation, arguments = (
                    "work.task.revise",
                    {
                        "project_id": project.project_id,
                        "task": {
                            "id": receipts["work.task.create"]["result"]["task_id"],
                            "revision": 2,
                        },
                        "action": "edit",
                        "goal": "Versioned pressure, flow and supply condition report",
                        "sources": [],
                        "reason": "AI-owned unaccepted scope maintenance",
                    },
                )
            elif maintenance and step == 5:
                helper = next(
                    row
                    for row in receipts["work.plan.apply"]["result"]["plan_tasks"]
                    if row["key"] == "evt_conditions"
                )
                operation, arguments = (
                    "work.task.create",
                    {
                        "project_id": project.project_id,
                        "plan_task": {"id": helper["id"], "revision": 2},
                        "title": "Fixed operating conditions",
                        "goal": "Sourced pump conditions",
                        "outcomes": [
                            {"key": "conditions", "text": "Operating conditions", "required": True}
                        ],
                        "sources": [],
                        "reason": "Actual checked helper work",
                    },
                )
            elif maintenance and step == 6:
                operation, arguments = (
                    "work.task.revise",
                    {
                        "project_id": project.project_id,
                        "task": {"id": self.primary_task, "revision": 3},
                        "action": "merge",
                        "merge_from": [
                            {"id": receipts["work.task.create"]["result"]["task_id"], "revision": 1}
                        ],
                        "outcomes": [
                            {
                                "key": "performance_report",
                                "text": "Pump performance",
                                "required": True,
                            },
                            {"key": "conditions", "text": "Operating conditions", "required": True},
                        ],
                        "sources": [],
                        "reason": "Registered own unaccepted pump work merge",
                    },
                )
            elif step == (7 if maintenance else 5):
                operation, arguments = (
                    "work.stage.adopt",
                    {
                        "project_id": project.project_id,
                        "expected_project_revision": 3,
                        "expected_governance_revision": 0,
                        "template": "framework",
                        "reason": "Adopt actual fixed checked stage path",
                    },
                )
            else:
                assert step == (8 if maintenance else 6)
                stage = next(
                    row
                    for row in receipts["work.stage.adopt"]["result"]["stages"]
                    if row["key"] == "evt"
                )
                operation, arguments = (
                    "work.stage.milestone.bind",
                    {
                        "project_id": project.project_id,
                        "expected_project_revision": 3,
                        "expected_governance_revision": 1,
                        "stage_id": stage["id"],
                        "task_key": "task_evt",
                        "reason": "Bind actual checked pump performance predecessor",
                    },
                )
            assert operation in visible
            return ModelTurn(
                calls=(ToolCall(id=f"native-{self.calls}", name=operation, arguments=arguments),),
                usage=ProviderUsage(30, 10),
            )

    provider = OfflinePumpPlanner()
    adapters = replace(
        bootstrap.adapters(),
        provider_client=provider,
        cost_required=False,
        provider_for=lambda *_: "offline-pump-planning-no-egress",
        preload=lambda _: ("work_management",),
    )
    monkeypatch.setattr(setup.engine, "_pdos_agent_kernel_adapters", None, raising=False)
    configure_agent_kernel(setup.engine, adapters)

    async def actual():
        binary = Path(__file__).resolve().parents[4] / ".local/tools/temporal"
        assert binary.is_file()
        environment = await WorkflowEnvironment.start_local(dev_server_existing_path=str(binary))
        try:
            port = TemporalPort(environment.client, task_queue="npi-pump-offline-" + str(uuid4()))
            original_binding = bootstrap.binding_for

            def binding(*args):
                value = original_binding(*args)
                value.token_limit = 2_000_000
                return value

            if g0_event:
                # The unmetered offline transport reserves wire bytes. G0 and
                # HTTP use the same explicit synthetic run allowance here.
                monkeypatch.setattr(Bootstrap, "binding_for", lambda _self, *args: binding(*args))

            app = create_app(
                setup.engine,
                setup.auth,
                agent_runtime_ports=runtime,
                agent_api_ports=replace(bootstrap.api_ports(port), binding_for=binding),
            )
            with ThreadPoolExecutor(max_workers=2) as executor:
                async with graph_worker(
                    environment.client,
                    port.task_queue,
                    setup.engine,
                    executor,
                    technical_engine=setup.dispatch,
                ):
                    async with httpx.AsyncClient(
                        transport=httpx.ASGITransport(app=app), base_url="http://synthetic.local"
                    ) as http:
                        path = f"/v1/categories/{setup.category}/agent-runs"
                        payload = {
                            "goal": "按固定框架生成并办理合成泵项目计划",
                            "idempotency_key": str(uuid4()),
                            "product_id": str(setup.product),
                            "project_id": project.project_id,
                        }
                        if g0_event:
                            from pdos_next.core.dispatch.outbox import acknowledge, claim_events
                            from pdos_next.domain.projects.npi.continuation import queue
                            from pdos_next.workflows.transport import TemporalSender

                            envelope = next(
                                event for event in claim_events(setup.dispatch, setup.tenant, 100)
                                if event.event_type == "project.created"
                                and event.subject_id == project.project_id
                            )
                            sender = TemporalSender(
                                environment.client, port.task_queue, business_engine=setup.engine
                            )
                            dispatched = await sender(envelope)
                            assert acknowledge(setup.dispatch, envelope, workflow_id=dispatched)
                            reference = queue(setup.engine, envelope)
                            identity = UUID(reference["subject_id"])
                            assert dispatched == workflow_id(setup.tenant, identity)
                            assert await sender(envelope) == dispatched
                        else:
                            started = await http.post(path, headers=setup.headers, json=payload)
                            assert started.status_code == 202, started.text
                            identity = UUID(started.json()["run_id"])
                        handle = environment.client.get_workflow_handle(
                            workflow_id(setup.tenant, identity)
                        )
                        outcome = await asyncio.wait_for(handle.result(), 90)
                        if outcome["status"] != "completed":
                            from pdos_next.agent.session.models import AgentRun

                            with Session(setup.admin) as s:
                                actual_run = s.get(AgentRun, identity)
                                diagnostic = {"outcome": outcome, "model_calls": provider.calls,
                                              "result": actual_run.result,
                                              "token_limit": actual_run.token_limit,
                                              "used_tokens": actual_run.used_tokens}
                        else:
                            diagnostic = outcome
                        assert outcome["status"] == "completed", diagnostic
                        if g0_event:
                            assert queue(setup.engine, envelope)["subject_id"] == str(identity)
                        else:
                            repeated = await http.post(path, headers=setup.headers, json=payload)
                            assert repeated.status_code == 202 and repeated.json()["run_id"] == str(
                                identity
                            )
                        if maintenance:
                            assert provider.calls == 10
                        else:
                            assert provider.calls == (8 if qualified else 3)
                        with Session(setup.admin) as s:
                            written = list(
                                s.scalars(select(Receipt).where(Receipt.agent_run_id == identity))
                            )
                            ledger = list(
                                s.scalars(
                                    select(AgentToolCall).where(
                                        AgentToolCall.run_id == identity,
                                        AgentToolCall.execution_binding["kind"].astext
                                        == "domain_t0",
                                    )
                                )
                            )
                            if maintenance:
                                from pdos_next.domain.projects.npi.derivation_models import (
                                    WorkDerivation,
                                )

                                derived = list(
                                    s.scalars(
                                        select(WorkDerivation).where(
                                            WorkDerivation.run_id == identity,
                                        )
                                    )
                                )
                                assert len(written) == 9 and len(ledger) == 8
                                assert len(derived) == 1
                                assert derived[0].call_id in {row.id for row in ledger}
                                assert derived[0].receipt_id in {row.id for row in written}
                            else:
                                assert len(written) == len(ledger) == (6 if qualified else 0)
                            if qualified:
                                assert all(
                                    row.actor_id == setup.agent and row.confirmation_id is None
                                    for row in written
                                )
                                assert all(
                                    row.state == "completed" and row.receipt_id for row in ledger
                                )
                            else:
                                event = s.scalar(
                                    select(AgentEvent).where(
                                        AgentEvent.run_id == identity,
                                        AgentEvent.body["type"].astext == "npi_plan_candidate",
                                    )
                                )
                                candidate = event.body["command"]
                        if not qualified:
                            command_path = f"/v1/categories/{setup.category}/commands"
                            preview = await http.post(
                                command_path + "/preview", headers=setup.headers, json=candidate
                            )
                            assert preview.status_code == 200, preview.text
                            confirmed = await http.post(
                                command_path, headers=setup.headers, json=preview.json()["command"]
                            )
                            assert confirmed.status_code == 200, confirmed.text
                            with Session(setup.admin) as s:
                                receipt = s.get(Receipt, UUID(confirmed.json()["id"]))
                                assert (
                                    receipt.actor_id == setup.human
                                    and receipt.confirmation_id is not None
                                )
        finally:
            await environment.shutdown()

    asyncio.run(actual())

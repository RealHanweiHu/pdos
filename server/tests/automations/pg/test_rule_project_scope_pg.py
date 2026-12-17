"""P290 items 6-8: a rule's project scope, and external waits inside 小Pai's own work."""

# ruff: noqa: F811 - imported fixtures intentionally register their dependency tree

from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings import instructed_direct, private_drafts
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.domain_bindings.host import BoundHost
from pdos_next.agent.governance import policy
from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.core.dispatch.outbox import claim_events
from pdos_next.core.service import EVENTS, digest
from pdos_next.domain.automations import runtime, service_runtime, templates
from pdos_next.domain.automations.service_models import AutomationServiceAttempt
from pdos_next.domain.projects.work.constants import CREATE
from pdos_next.errors import DomainError
from tests.agent.kernel.test_generic_candidates_batch2_pg import _run as agent_run
from tests.automations.pg.test_service_automation_pg import _activate, _ready
from tests.automations.pg.test_service_automation_pg import _spec as rule_spec
from tests.automations.pg.test_status_cadence_pg import _draft, _enable
from tests.projects.work_pg import test_workflow as flow
from tests.projects.work_pg.test_workflow import original_security_work  # noqa: F401
from tests.projects.work_pg.test_workflow import work as work_case  # noqa: F401

WAIT = "work.external_wait.record"


@pytest.fixture
def project(request):
    return request.getfixturevalue("work_case")


def _event_spec(work, wallet, project_id):
    return {
        **rule_spec(
            work.setup,
            wallet,
            kind="domain_event",
            config={
                "event_types": [EVENTS[CREATE]],
                "subject_id": None,
                "merge_window_seconds": 0,
                "expires_at": None,
                "project_id": str(project_id),
            },
        ),
        "product_id": str(work.setup.product),
    }


def test_event_rule_starts_a_run_of_its_own_project(project):
    work, setup = project, project.setup
    wallet = _ready(setup)
    # A project this person cannot see is refused when the rule is saved.
    refused = _draft(work, _event_spec(work, wallet, uuid4()), setup.human)
    assert refused.status_code == 403, refused.text

    _, ref = _activate(setup, _event_spec(work, wallet, work.project_id))
    claim_events(setup.dispatch, setup.tenant, limit=100)  # earlier set-up events
    flow.execute(work, CREATE, flow.payload(
        work, title="泵测报告", goal="交付可核对的泵测报告",
        outcomes=[{"key": "report", "text": "泵测报告", "required": True}], plan_task=None,
    ))
    [event] = [
        row for row in claim_events(setup.dispatch, setup.tenant, limit=100)
        if row.event_type == EVENTS[CREATE]
    ]
    with service_runtime.session(setup.engine, ref) as session:
        assert service_runtime.event_project(session, event) == work.project_id
    attempt_id = service_runtime.queue_event(setup.engine, ref, event)
    assert attempt_id is not None
    assert service_runtime.tick(setup.engine, ref)["state"] == "active"
    with Session(setup.admin) as session:
        attempt = session.get(AutomationServiceAttempt, UUID(attempt_id))
        assert (attempt.state, attempt.depth) == ("admitted", 0), attempt.error_code
        run = session.get(AgentRun, attempt.run_id)
        assert run.project_id == work.project_id
        assert runtime.cascaded(session, run) is False
        assert runtime.binding(session, run)[1].trigger_config["project_id"] == str(
            work.project_id
        )


def test_event_of_another_project_does_not_start_the_rule(project, monkeypatch):
    work, setup = project, project.setup
    wallet = _ready(setup)
    _, ref = _activate(setup, _event_spec(work, wallet, work.project_id))
    claim_events(setup.dispatch, setup.tenant, limit=100)
    flow.execute(work, CREATE, flow.payload(
        work, title="泵测报告", goal="交付可核对的泵测报告",
        outcomes=[{"key": "report", "text": "泵测报告", "required": True}], plan_task=None,
    ))
    [event] = [
        row for row in claim_events(setup.dispatch, setup.tenant, limit=100)
        if row.event_type == EVENTS[CREATE]
    ]
    for other in (uuid4(), None):
        monkeypatch.setattr(service_runtime, "event_project", lambda s, e, other=other: other)
        assert service_runtime.queue_event(setup.engine, ref, event) is None


def test_external_wait_is_written_directly_unless_outside_content_was_read(project, monkeypatch):
    work, setup = project, project.setup
    _ready(setup)
    _enable(setup, "work_management")
    f = agent_run(work, "work.task.assign")
    bootstrap = Bootstrap(setup.engine)
    bootstrap.route = lambda *_: f.route
    host = BoundHost(
        f.store,
        replace(bootstrap.adapters(), route_for=lambda _: f.route, tool_registry=f.registry),
    )
    skill = f.catalog.configuration("work_management")
    assert host.qualified(f.scope, skill, WAIT) is True
    # Tasks stay cards (D1012); only the external wait is judged by the closed list here.
    assert host.qualified(f.scope, skill, CREATE) is False

    monkeypatch.setattr(runtime, "cascaded", lambda session, run: True)
    assert host.qualified(f.scope, skill, WAIT) is False
    monkeypatch.undo()

    _call(setup, f, "research.search")
    assert host.qualified(f.scope, skill, WAIT) is False
    # Not even a formally qualified skill writes it after reading outside content.
    monkeypatch.setattr(policy, "qualified", lambda *args, **kwargs: True)
    assert host.qualified(f.scope, skill, WAIT) is False


def _call(setup, f, tool, *, request=None, kind="web"):
    """One completed read in this Run's ledger; a facade read names its real model request."""
    with Session(setup.admin) as session, session.begin():
        binding = {"kind": "unbound"}
        arguments = {"kind": kind, "query": "泵体"} if request is None else request
        if tool.startswith("workspace."):
            model = AgentToolCall(
                id=uuid4(), tenant_id=setup.tenant, run_id=f.scope.run_id, call_key=str(uuid4()),
                input_digest="0" * 64, tool="model.call", state="completed",
                result={"calls": [{"name": tool, "arguments": arguments}]},
            )
            session.add(model)
            session.flush()
            binding = {"kind": "read", "model_call_id": str(model.id), "response_index": 0}
        row = AgentToolCall(
            id=uuid4(), tenant_id=setup.tenant, run_id=f.scope.run_id, call_key=str(uuid4()),
            input_digest=digest([tool, arguments]), tool=tool, state="completed",
            result={"items": []}, execution_binding=binding,
        )
        session.add(row)
        return row.id


@pytest.mark.parametrize(
    "tool,arguments,blocked",
    [
        ("workspace.search", {"kind": "evidence", "query": "泵体"}, False),
        ("workspace.search", {"kind": "web", "query": "泵体"}, True),
        ("workspace.inspect", {"kind": "conversation_history"}, True),
    ],
)
def test_outside_content_is_recognised_behind_the_default_read_tools(
    project, tool, arguments, blocked
):
    work, setup = project, project.setup
    _ready(setup)
    _enable(setup, "work_management")
    f = agent_run(work, "work.task.assign")
    _call(setup, f, tool, request=arguments)
    with f.store.transaction(f.scope) as (session, run):
        for operation in (WAIT, "work.task.accept", "scope_note.save"):
            assert instructed_direct._taint_blocks(session, run, operation) is blocked


def test_only_the_run_s_own_external_wait_is_written_directly(project):
    work, setup = project, project.setup
    _ready(setup)
    _enable(setup, "work_management")
    f = agent_run(work, "work.task.assign")
    with f.store.transaction(f.scope) as (session, _):
        def refuses(arguments):
            return private_drafts.refuses_direct(session, f.scope, WAIT, arguments)

        assert refuses({"record": {"action": "create"}}) is False
        existing = {"id": str(uuid4()), "revision": 1}
        for action in ("close", "details", "commitment", "reply", "reopen", "transfer_request"):
            assert refuses({"wait": existing, "record": {"action": action}}) is True
        assert refuses({"wait": existing, "record": {"action": "create"}}) is True
        assert refuses({}) is True


def test_a_closed_project_s_events_are_not_queued(project):
    work, setup = project, project.setup
    wallet = _ready(setup)
    _, ref = _activate(setup, _event_spec(work, wallet, work.project_id))
    claim_events(setup.dispatch, setup.tenant, limit=100)
    flow.execute(work, CREATE, flow.payload(
        work, title="泵测报告", goal="交付可核对的泵测报告",
        outcomes=[{"key": "report", "text": "泵测报告", "required": True}], plan_task=None,
    ))
    [event] = [
        row for row in claim_events(setup.dispatch, setup.tenant, limit=100)
        if row.event_type == EVENTS[CREATE]
    ]
    for name in ("project_paused", "bound_project"):
        with pytest.MonkeyPatch.context() as patch:
            if name == "project_paused":
                patch.setattr(service_runtime, name, lambda s, config: True)
            else:
                def unseen(s, ctx, spec):
                    raise DomainError("FORBIDDEN_SCOPE", "synthetic", 403)

                patch.setattr(templates, name, unseen)
            assert service_runtime.queue_event(setup.engine, ref, event) is None
    assert service_runtime.queue_event(setup.engine, ref, event) is not None


def test_saving_a_project_rule_keeps_older_rules_digests(project):
    """A rule without a project serialises exactly as before, so saved digests still match."""
    from pdos_next.domain.automations.schemas import EventTrigger

    value = EventTrigger(event_types=["work.task_created"]).model_dump(mode="json")
    assert "project_id" not in value

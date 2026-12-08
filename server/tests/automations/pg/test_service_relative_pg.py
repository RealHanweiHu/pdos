"""An actual plan-task clock drives one bounded service rule.

Only root runs this isolated PG/HTTP case. Real plan/work/confirmation/source owners
remain in the path; the offset moves the due moment relative to the plan's own date and
never backdates a recorded fact or changes the server clock. No model, network or
business-row insertion is used. (D853: plan-task clocks are the only relative source
since internal commitments were removed.)
"""

from datetime import datetime, timedelta
from uuid import UUID

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentRun
from pdos_next.core.models import now
from pdos_next.domain.automations import service_runtime
from pdos_next.domain.automations.service_models import AutomationServiceAttempt
from pdos_next.domain.projects.models import Project, ProjectTask
from pdos_next.domain.projects.work import owner
from pdos_next.domain.projects.work.constants import (
    ACCEPT,
    ASSIGN,
    CREATE,
    REVIEW,
    START,
    SUBMIT,
)
from pdos_next.domain.projects.work.forecast import dates_by_plan_key
from tests.automations.pg.test_manual_workflow import reading
from tests.automations.pg.test_service_automation_pg import _activate, _ready, _spec, _state
from tests.projects.test_forecast_refresh_pg import applied_plan
from tests.projects.work_pg import test_workflow as flow
from tests.projects.work_pg.test_workflow import original_security_work  # noqa: F401
from tests.projects.work_pg.test_workflow import work as work_case  # noqa: F401

CLOCK = "earliest_finish"


@pytest.fixture
def relative_work(request):
    return request.getfixturevalue("work_case")


def _save(work, operation, *, actor=None, **values):
    _, receipt = flow.execute(work, operation, flow.payload(work, **values), actor=actor)
    return receipt


def _attempts(setup, grant_id):
    with Session(setup.admin) as session:
        return list(
            session.execute(
                select(AutomationServiceAttempt.__table__)
                .where(AutomationServiceAttempt.service_grant_id == UUID(grant_id))
                .order_by(AutomationServiceAttempt.created_at, AutomationServiceAttempt.id)
            ).mappings()
        )


def _computed(work, key):
    """P264 / D859 part 2: the clock of the task the plan item became, computed from tasks."""
    with flow.scoped(work) as session:
        project = owner.project(session, work.setup.ctx, work.setup.product, work.project_id)
        return datetime.fromisoformat(
            dates_by_plan_key(session, work.setup.ctx, project)[key]["forecast"][CLOCK]
        )


def _dated_plan_task(work):
    """The first task of the applied plan whose forecast has the selected clock."""
    with Session(work.setup.admin) as session:
        project = session.get(Project, work.project_id)
        tasks = session.scalars(
            select(ProjectTask)
            .where(ProjectTask.plan_id == project.current_plan_id)
            .order_by(ProjectTask.key)
        ).all()
        for task in tasks:
            if isinstance(task.forecast, dict) and task.forecast.get(CLOCK):
                return task.id, task.key, datetime.fromisoformat(task.forecast[CLOCK])
    raise AssertionError("The applied plan has no task with a dated forecast")


def _relative_rule(work, wallet, plan_task_id, offset_seconds, *, conditions=None):
    spec = _spec(
        work.setup,
        wallet,
        kind="relative_milestone",
        config={
            "source_kind": "plan_task",
            "project_id": str(work.project_id),
            "task_id": str(plan_task_id),
            "clock": CLOCK,
            "offset_seconds": offset_seconds,
            "expires_at": None,
        },
    )
    if conditions is not None:
        spec["conditions"] = conditions
    return _activate(work.setup, spec)


def test_actual_plan_clock_admits_once_and_completed_condition_stops(relative_work):
    work, setup = relative_work, relative_work.setup
    wallet = _ready(setup)
    applied_plan(work)
    plan_task_id, plan_key, _stored = _dated_plan_task(work)
    # Adopting the plan made the item a task; the clock is that task's computed date.
    source_at = _computed(work, plan_key)
    created = _save(
        work,
        CREATE,
        title="Synthetic drawing kept to the plan clock",
        goal="Keep the actual plan clock and the work task traceable",
        outcomes=[{"key": "drawing", "text": "Traceable drawing outcome", "required": True}],
        plan_task=None,
    )
    work.task_id = UUID(created["result"]["task_id"])
    _save(
        work,
        ASSIGN,
        task=flow.task(work, "proposed"),
        assignee_id=str(setup.peer),
        recipient_id=str(setup.human),
    )
    _save(work, ACCEPT, actor=setup.peer, task=flow.task(work, "assigned"))
    conditions = {
        "task_id": str(work.task_id),
        "only_states": ["accepted", "in_progress", "submitted"],
        "stop_states": ["completed"],
    }

    # Due five minutes ago, whatever the plan's own date: the offset carries the difference.
    due = int((now() - timedelta(minutes=5) - source_at).total_seconds())
    rule_id, ref = _relative_rule(work, wallet, plan_task_id, due, conditions=conditions)
    assert service_runtime.tick(setup.engine, ref)["state"] == "active"
    admitted = _attempts(setup, ref["grant_id"])
    assert len(admitted) == 1 and admitted[0]["state"] == "admitted"
    origin = admitted[0]["origin"]
    assert origin["source_kind"] == "plan_task" and origin["clock"] == CLOCK
    assert origin["task_id"] == str(plan_task_id) and origin["task_key"] == plan_key
    assert origin["work_task_id"]
    assert datetime.fromisoformat(origin["source_at"]) == source_at
    assert origin["offset_seconds"] == due
    before_repeat = _state(setup)
    assert service_runtime.tick(setup.engine, ref)["state"] == "active"
    assert _state(setup) == before_repeat
    assert reading(setup, rule_id)["rule"]["admitted_count"] == 1

    _save(
        work,
        START,
        actor=setup.peer,
        task=flow.task(work, "accepted"),
        **flow.clock_fields(),
    )
    _save(
        work,
        SUBMIT,
        actor=setup.peer,
        task=flow.task(work, "in_progress"),
        **flow.clock_fields(),
        results=[
            {
                "key": "drawing",
                "text": "Recorded synthetic drawing outcome with its actual original source",
                "status": "present",
                "sources": [work.source],
            }
        ],
    )
    _save(
        work,
        REVIEW,
        task=flow.task(work, "submitted"),
        decision="accepted",
        **flow.clock_fields(),
        checks=flow.checks("drawing"),
    )
    flow.task(work, "completed")
    assert service_runtime.tick(setup.engine, ref) == {
        "state": "stopped",
        "wake_at": None,
        "reason": "GOAL_REACHED",
    }
    final = reading(setup, rule_id)
    assert final["rule"]["service_grant"]["state"] == "stopped"
    assert final["rule"]["admitted_count"] == 1
    assert {row["run_id"] for row in final["runs"]} == {str(admitted[0]["run_id"])}
    with Session(setup.admin) as session:
        run = session.get(AgentRun, admitted[0]["run_id"])
        assert run.state == "queued" and run.cancel_epoch == 0

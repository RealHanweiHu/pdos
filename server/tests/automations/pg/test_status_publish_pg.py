"""P290 / D1010: the weekly report a rule publishes on its slot, and its withdrawal.

Real rule confirmation, service grant, report command and database guards stay in the path.
The Temporal wait is outside this slice: the tick Activity's body is called directly.
"""

# ruff: noqa: F811 - imported fixtures intentionally register their dependency tree

import time
from copy import deepcopy
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.core.models import Grant, now
from pdos_next.domain.automations import service_runtime, status_publish
from pdos_next.domain.automations.schemas import PAUSE
from pdos_next.domain.automations.service_models import AutomationServiceAttempt
from pdos_next.domain.automations.templates import PUBLISH_PROMISE, STATUS_PUBLISH, TEMPLATES
from pdos_next.domain.automations.trigger_time import Schedule
from pdos_next.domain.projects.work import status_auto
from pdos_next.domain.projects.work.constants import CREATE, STATUS
from pdos_next.domain.projects.work.models import ProjectStatusPublication, ProjectStatusUpdate
from pdos_next.errors import DomainError
from tests.agent.kernel import test_skill_management as skills
from tests.automations.pg.test_manual_workflow import reading
from tests.automations.pg.test_service_automation_pg import _activate, _control, _ready
from tests.projects.work_pg import test_workflow as flow
from tests.projects.work_pg.test_followup_pg import decide
from tests.projects.work_pg.test_workflow import original_security_work  # noqa: F401
from tests.projects.work_pg.test_workflow import work as work_case  # noqa: F401

WITHDRAW = "work.status_update.withdraw"
DEFAULTS = next(t for t in TEMPLATES if t["key"] == STATUS_PUBLISH)["defaults"]


@pytest.fixture
def report(request):
    work = request.getfixturevalue("work_case")
    _ready(work.setup)
    return work


def spec(work, first_at, **changes):
    value = {
        key: DEFAULTS[key] for key in ("name", "goal", "purpose", "stop_condition")
    } | {
        "trigger_kind": "schedule",
        "trigger_config": {
            "first_at": first_at.isoformat(),
            "original_timezone": "UTC",
            "interval_seconds": DEFAULTS["interval_seconds"],
            "expires_at": None,
            "project_id": str(work.project_id),
        },
        "conditions": {"task_id": None, "only_states": [], "stop_states": ["completed"]},
        "max_cascade_depth": 0,
        "external_sources_enabled": False,
        "product_id": str(work.setup.product),
        "skill_keys": [],
        "validation_budget_id": None,
        "token_limit": 1,
        "budget": {
            "limit_micro_usd": 0,
            "input_token_limit": 0,
            "output_token_limit": 0,
            "call_limit": 0,
        },
        "cooldown_seconds": 0,
        "max_runs": 3,
        "allow_network": False,
        "mcp_tools": [],
        "cross_object_write": False,
        "template": STATUS_PUBLISH,
    }
    value.update(changes)
    return value


def enable(work, *, seconds=6):
    """Enable the rule, then return its reference and its first slot."""
    slot = now() + timedelta(seconds=seconds)
    rule_id, ref = _activate(work.setup, spec(work, slot))
    return rule_id, ref, slot


def arrive(slot):
    time.sleep(max(0, (slot - now()).total_seconds()) + 0.05)


def rows(work, model=ProjectStatusPublication):
    with Session(work.setup.admin) as session:
        return list(
            session.scalars(
                select(model)
                .where(model.project_id == work.project_id)
                .order_by(model.created_at)
            )
        )


def progress(work, title="合成结构 3D 设计"):
    return flow.execute(
        work,
        CREATE,
        flow.payload(
            work,
            title=title,
            goal="Deliver a traceable outcome",
            outcomes=[{"key": "drawing", "text": "Actual drawing", "required": True}],
            plan_task=None,
        ),
    )[1]


def publish_by_hand(work, **fields):
    value = {"fact_summary": "本人写的周报", "next_steps": "继续", "task_refs": [], **fields}
    return flow.execute(work, STATUS, flow.payload(work, **value))[1]


def withdraw(work, update_id, *, actor=None, reason="数据有误", status=200):
    """The page's own path: preview, then the confirmed command."""
    command = flow.cmd(
        work.setup,
        WITHDRAW,
        {
            "project_id": str(work.project_id),
            "status_update_id": str(update_id),
            "reason": reason,
        },
    )
    prepared = flow.send(work, command, actor=actor, preview=True)
    if status != 200:
        assert prepared.status_code == status, prepared.text
        return None
    assert prepared.status_code == 200, prepared.text
    response = flow.send(work, prepared.json()["command"], actor=actor)
    assert response.status_code == 200, response.text
    return response.json()


def cadence(work):
    response = work.setup.client.get(
        flow.root(work) + "/project-work/status-cadence",
        params={"project_id": str(work.project_id)},
        headers=flow.headers(work),
    )
    assert response.status_code == 200, response.text
    return response.json()["cadence"]


def test_report_goes_out_once_on_its_slot_and_its_withdrawal_hides_it_everywhere(report):
    work = report
    rule_id, ref, slot = enable(work)
    progress(work)
    before = decide(work)[f"status_update_scheduled:{work.project_id}"]
    assert before["title"] == "今天自动发布项目周报"
    assert datetime.fromisoformat(before["due_at"]) == slot

    # Before the slot nothing is published.
    assert service_runtime.tick(work.setup.engine, ref)["state"] == "active"
    assert rows(work) == []

    arrive(slot)
    for _ in range(2):
        assert service_runtime.tick(work.setup.engine, ref)["state"] == "active"
    [outcome] = rows(work)
    assert (outcome.state, outcome.reason) == ("published", None)
    assert outcome.slot_at == slot and str(outcome.rule_id) == rule_id
    [update] = rows(work, ProjectStatusUpdate)
    assert update.id == outcome.status_update_id and update.actor_id == work.setup.human
    assert update.fact_summary.startswith("（按项目周报规则自动发布")
    with Session(work.setup.admin) as session:  # no Run, no model
        assert session.scalar(
            select(AutomationServiceAttempt.id).where(
                AutomationServiceAttempt.service_grant_id == UUID(ref["grant_id"])
            )
        ) is None

    shown = flow.workspace(work)
    assert shown["updates"][0]["automatic"]["rule_id"] == rule_id
    assert shown["withdrawn_updates"] == []
    state = cadence(work)
    assert state["mode"] == "publish" and state["status"] == "on_track"
    assert state["last_outcome"]["state"] == "published"
    assert f"status_update_scheduled:{work.project_id}" not in decide(work)

    # A member who neither published it nor owns the project cannot withdraw it.
    withdraw(work, update.id, actor=work.setup.peer, status=403)
    receipt = withdraw(work, update.id)
    assert receipt["subject_type"] == "project_status_withdrawal"
    shown = flow.workspace(work)
    assert shown["updates"] == []
    [hidden] = shown["withdrawn_updates"]
    assert hidden["id"] == str(update.id) and hidden["withdrawn_reason"] == "数据有误"
    state = cadence(work)
    assert state["latest_update_at"] is None
    assert state["last_outcome"]["withdrawn"] is True
    assert state["last_outcome"]["message"] == "已发布，后来撤回。"
    withdraw(work, update.id, status=409)
    # The slot was answered; withdrawing it does not publish it again.
    service_runtime.tick(work.setup.engine, ref)
    assert len(rows(work, ProjectStatusUpdate)) == 1


def test_owner_s_own_report_and_a_quiet_period_stay_unrepeated(report):
    work = report
    _, ref, slot = enable(work, seconds=8)
    publish_by_hand(work)
    assert f"status_update_scheduled:{work.project_id}" not in decide(work)
    arrive(slot)
    service_runtime.tick(work.setup.engine, ref)
    [outcome] = rows(work)
    assert (outcome.state, outcome.reason) == ("skipped", status_auto.OWNER_PUBLISHED)
    assert len(rows(work, ProjectStatusUpdate)) == 1


def test_nothing_happened_publishes_nothing_and_is_not_a_missing_report(report):
    work = report
    _, ref, slot = enable(work)
    arrive(slot)
    service_runtime.tick(work.setup.engine, ref)
    [outcome] = rows(work)
    assert (outcome.state, outcome.reason) == ("skipped", status_auto.NO_PROGRESS)
    assert rows(work, ProjectStatusUpdate) == []
    assert cadence(work)["status"] == "on_track"


def test_a_stopped_rule_publishes_nothing_even_when_its_wake_is_already_running(report):
    work = report
    rule_id, ref, slot = enable(work)
    progress(work)
    rule = reading(work.setup, rule_id)["rule"]
    paused = skills.post(work.setup, _control(work.setup, rule, PAUSE))
    assert paused.status_code == 200, paused.text
    arrive(slot)
    assert service_runtime.tick(work.setup.engine, ref)["state"] == "stopped"
    assert status_publish.publish(work.setup.engine, ref, slot) is None
    assert rows(work) == [] and rows(work, ProjectStatusUpdate) == []


def test_refused_publication_is_recorded_and_handed_to_the_owner(report, monkeypatch):
    work = report
    _, ref, slot = enable(work)
    progress(work)
    arrive(slot)

    def refuse(*args, **kwargs):
        raise DomainError("FORBIDDEN_SCOPE", "synthetic refusal", 403)

    monkeypatch.setattr(status_publish, "execute", refuse)
    service_runtime.tick(work.setup.engine, ref)
    [outcome] = rows(work)
    assert (outcome.state, outcome.reason) == ("blocked", status_auto.REFUSED)
    key = f"status_update_blocked:{work.project_id}"
    item = decide(work)[key]
    assert item["reason"] == status_auto.REASONS[status_auto.REFUSED]
    monkeypatch.undo()
    publish_by_hand(work)
    assert key not in decide(work)


def test_the_same_words_after_a_withdrawal_are_refused_not_replayed(report):
    work = report
    first = publish_by_hand(work)
    # The publisher is the owner here; the same report can be withdrawn by either.
    withdraw(work, first["subject_id"])
    command, _ = flow.inputs(
        work,
        STATUS,
        flow.payload(work, fact_summary="本人写的周报", next_steps="继续", task_refs=[]),
    )
    again = flow.send(work, command)
    assert again.status_code == 409, again.text
    assert "已经撤回" in again.json()["message"]
    assert publish_by_hand(work, fact_summary="改过的周报")["subject_id"] != first["subject_id"]


def test_the_original_request_is_not_answered_with_a_withdrawn_report(report):
    work = report
    value = {"fact_summary": "本人写的周报", "next_steps": "继续", "task_refs": []}
    command, receipt = flow.execute(work, STATUS, flow.payload(work, **value))
    assert flow.send(work, command).json()["id"] == receipt["id"]
    withdraw(work, receipt["subject_id"])
    again = flow.send(work, command)
    assert again.status_code == 409 and "已经撤回" in again.json()["message"]


def test_an_owner_left_with_read_access_only_stops_the_rule(report):
    work, setup = report, report.setup
    _, ref, slot = enable(work)
    progress(work)
    with Session(setup.admin) as session, session.begin():
        session.execute(
            update(Grant)
            .where(Grant.principal_id == setup.human, Grant.category_id == setup.category)
            .values(can_write=False)
        )
    arrive(slot)
    answer = service_runtime.tick(setup.engine, ref)
    assert (answer["state"], answer["reason"]) == ("stopped", "SCOPE_INVALID")
    assert rows(work) == [] and rows(work, ProjectStatusUpdate) == []
    assert service_runtime.tick(setup.engine, ref)["state"] == "stopped"


def test_the_rule_stops_at_its_run_limit(report):
    work = report
    slot = now() + timedelta(seconds=6)
    _, ref = _activate(work.setup, spec(work, slot, max_runs=1))
    progress(work)
    arrive(slot)
    assert service_runtime.tick(work.setup.engine, ref)["state"] == "active"
    assert [row.state for row in rows(work)] == ["published"]
    answer = service_runtime.tick(work.setup.engine, ref)
    assert (answer["state"], answer["reason"]) == ("stopped", "MAX_RUNS")
    # Two wakes that both passed the first check: the second is refused under the lock.
    assert status_publish.publish(work.setup.engine, ref, slot + timedelta(days=7)) is None
    assert len(rows(work)) == 1


def test_an_authorization_that_ran_out_before_publishing_publishes_nothing(report):
    work = report
    slot = now() + timedelta(seconds=6)
    value = spec(work, slot)
    value["trigger_config"]["expires_at"] = (slot + timedelta(seconds=2)).isoformat()
    _, ref = _activate(work.setup, value)
    progress(work)
    arrive(slot + timedelta(seconds=2))
    # A wake that found the slot just before the end publishes nothing after it.
    assert status_publish.publish(work.setup.engine, ref, slot) is None
    assert rows(work) == [] and rows(work, ProjectStatusUpdate) == []
    assert service_runtime.tick(work.setup.engine, ref)["reason"] == "EXPIRED"


def test_database_refuses_answering_a_slot_that_has_not_arrived(report):
    work, setup = report, report.setup
    _, ref, slot = enable(work, seconds=600)
    from pdos_next.core.database import tenant_session

    with pytest.raises(DBAPIError, match="current enabled rule"):
        with tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.human,
            requester_id=setup.human,
            category_id=setup.category,
        ) as session:
            grant = session.execute(
                text("SELECT rule_id,published_version_id FROM automation_service_grants")
            ).one()
            session.add(
                ProjectStatusPublication(
                    tenant_id=setup.tenant,
                    category_id=setup.category,
                    product_id=setup.product,
                    project_id=work.project_id,
                    owner_id=setup.human,
                    visibility="category",
                    rule_id=grant.rule_id,
                    published_version_id=grant.published_version_id,
                    service_grant_id=UUID(ref["grant_id"]),
                    slot_at=slot,
                    state="skipped",
                    reason=status_auto.NO_PROGRESS,
                    created_at=slot + timedelta(seconds=1),
                )
            )
    assert rows(work) == []


def test_database_refuses_a_publication_row_without_its_enabled_rule(report):
    work, setup = report, report.setup
    _, ref, slot = enable(work)
    arrive(slot)
    from pdos_next.core.database import tenant_session

    with pytest.raises(DBAPIError):
        with tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.human,
            requester_id=setup.human,
            category_id=setup.category,
        ) as session:
            grant = session.execute(
                text("SELECT rule_id,published_version_id FROM automation_service_grants")
            ).one()
            session.add(
                ProjectStatusPublication(
                    tenant_id=setup.tenant,
                    category_id=setup.category,
                    product_id=setup.product,
                    project_id=work.project_id,
                    owner_id=setup.human,
                    visibility="category",
                    rule_id=grant.rule_id,
                    published_version_id=grant.published_version_id,
                    service_grant_id=UUID(ref["grant_id"]),
                    slot_at=slot,
                    state="published",
                    status_update_id=uuid4(),
                )
            )
    assert rows(work) == []


def test_database_refuses_marking_a_report_withdrawn_without_a_withdrawal(report):
    work = report
    publish_by_hand(work)
    with pytest.raises(DBAPIError), work.setup.engine.begin() as connection:
        connection.execute(text("UPDATE project_status_updates SET withdrawn_at=now()"))
    with pytest.raises(DBAPIError), work.setup.admin.begin() as connection:
        connection.execute(text("UPDATE project_status_updates SET withdrawn_at=now()"))


def test_review_lists_what_the_rule_does_and_rejects_a_model_budget(report):
    work = report
    value = spec(work, now() + timedelta(days=1))
    rule_id, _ = _activate(work.setup, value)
    rule = reading(work.setup, rule_id)["rule"]
    prepared = skills.preview(work.setup, _control(work.setup, rule, PAUSE))
    assert prepared["review"]["promise"] == PUBLISH_PROMISE
    from pydantic import ValidationError

    from pdos_next.domain.automations.schemas import AutomationSpec

    for changes in (
        {"validation_budget_id": str(uuid4())},
        {"product_id": None},
        {"trigger_config": {**value["trigger_config"], "project_id": None}},
        {"trigger_config": {**value["trigger_config"], "interval_seconds": 3600}},
    ):
        with pytest.raises(ValidationError):
            AutomationSpec.model_validate({**deepcopy(value), **changes})


@pytest.mark.parametrize(
    "config",
    [
        {"first_at": "2026-12-04T09:00:00+00:00", "interval_seconds": 7 * 86400},
        {"first_at": "2026-12-04T09:00:00+00:00", "interval_seconds": 14 * 86400},
        {"first_at": "2026-12-07T01:00:00+00:00", "calendar": "weekly_monday"},
        {"first_at": "2026-12-04T01:00:00+00:00", "calendar": "weekdays"},
        {
            "first_at": "2026-12-07T01:00:00+00:00",
            "calendar": "weekly_monday",
            "expires_at": "2026-12-20T00:00:00+00:00",
        },
    ],
)
def test_preview_slots_in_sql_agree_with_the_rule_s_own_schedule(report, config):
    config = {"original_timezone": "Asia/Shanghai", **config}
    schedule = Schedule.model_validate(config)
    start = datetime(2026, 12, 1, tzinfo=UTC)
    import json

    with work_connection(report) as connection:
        for hours in range(0, 24 * 35, 5):
            at = start + timedelta(hours=hours)
            previous, following = connection.execute(
                text("SELECT * FROM status_publication_slots(cast(:c AS jsonb), :at)"),
                {"c": json.dumps(config), "at": at},
            ).one()
            if schedule.expires_at is None or at < schedule.expires_at:
                assert previous == schedule.due(at), at
            if following is not None:
                assert schedule.due(following) == following and following > at
                assert schedule.due(following - timedelta(microseconds=1)) == previous


def work_connection(work):
    return work.setup.admin.connect()

"""P246 (Wave 2-4) unit tests: team-reversible T0, tracking metadata, boards, notifications."""

from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.agent.domain_bindings import private_drafts
from pdos_next.agent.governance import skill_quality
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.session.models import TenantSkillEnablement
from pdos_next.domain.change.implementation_owner import common_group_batch
from pdos_next.domain.my_work import boards
from pdos_next.domain.my_work.notifications import service as notification_service
from pdos_next.domain.projects import tracking
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.team.models import ProjectMember

SKILL = NS(key="work_management", version="1.0.0")
MODEL = "gpt-5.4"


def _scope(**overrides):
    base = {
        "tenant_id": uuid4(),
        "requester_id": uuid4(),
        "writer_id": uuid4(),
        "session_id": uuid4(),
        "run_id": uuid4(),
        "category_id": uuid4(),
        "product_id": uuid4(),
        "project_id": uuid4(),
    }
    return RunScope(**{**base, **overrides})


def _team_world(scope, *, enablement=None, project=None, is_member=False):
    enabled = NS(
        skill_key=SKILL.key,
        enabled=True,
        quality_paused=False,
        qualification_revoked=False,
        reviewed_at=None,
        qualified_skill_version=None,
        qualified_model_version=None,
    )
    proj = NS(
        id=scope.project_id,
        tenant_id=scope.tenant_id,
        category_id=scope.category_id,
        product_id=scope.product_id,
        owner_id=scope.requester_id,
        status="active",
    )
    rows = {
        TenantSkillEnablement: NS(**{**enabled.__dict__, **(enablement or {})}),
        Project: None if project is False else NS(**{**proj.__dict__, **(project or {})}),
        ProjectMember: uuid4() if is_member else None,
    }
    locked = []

    def scalar(query):
        desc = query.column_descriptions[0]
        entity = desc.get("entity")
        if getattr(query, "_for_update_arg", None) is not None:
            locked.append(entity)
        return rows.get(entity)

    return NS(scalar=scalar), locked


@pytest.fixture(autouse=True)
def _clean_quality(monkeypatch):
    monkeypatch.setattr(skill_quality, "open_hold", lambda *_: None)
    monkeypatch.setattr(
        skill_quality,
        "counts",
        lambda *_: skill_quality.Counts(0, 0, 0, 0, 0),
    )


@pytest.mark.parametrize(
    ("operation", "arguments"),
    [
        ("work.task.create", {"title": "结构评审"}),
        ("work.task.assign", {"assignee_id": str(uuid4())}),
        ("work.task.revise", {"action": "edit", "title": "更新标题"}),
        ("work.task.revise", {"payload": {"action": "edit", "goal": "更新目标"}}),
    ],
)
def test_p246_team_reversible_t0_allows_owner_and_active_member(operation, arguments):
    scope = _scope()
    session, locked = _team_world(scope)
    assert (
        private_drafts.team_reversible_t0_eligible(
            session, scope, SKILL, operation, arguments, model_version=MODEL, lock=True
        )
        is True
    )
    assert locked == [TenantSkillEnablement, Project]

    # Active non-owner project member is also permitted.
    member_session, _ = _team_world(scope, project={"owner_id": uuid4()}, is_member=True)
    assert (
        private_drafts.team_reversible_t0_eligible(
            member_session, scope, SKILL, operation, arguments, model_version=MODEL
        )
        is True
    )


@pytest.mark.parametrize(
    ("operation", "arguments"),
    [
        ("work.task.revise", {"action": "cancel"}),
        ("work.task.revise", {"action": "split"}),
        ("work.task.revise", {"action": "merge"}),
        ("work.task.revise", {}),
        ("proposal.g0.decide", {"outcome": "approved"}),
        ("release.package.release", {}),
        ("build.start", {}),
        ("work.task.review", {"decision": "accepted"}),
    ],
)
def test_p246_team_reversible_t0_rejects_destructive_and_t2_operations(operation, arguments):
    scope = _scope()
    session, _ = _team_world(scope)
    assert (
        private_drafts.team_reversible_t0_eligible(
            session, scope, SKILL, operation, arguments, model_version=MODEL
        )
        is False
    )


def test_p246_team_reversible_t0_rejects_non_member_inactive_project_and_isolation():
    scope = _scope()
    # Non-member cannot use team-reversible T0.
    outsider, _ = _team_world(scope, project={"owner_id": uuid4()}, is_member=False)
    assert (
        private_drafts.team_reversible_t0_eligible(
            outsider, scope, SKILL, "work.task.assign", {}, model_version=MODEL
        )
        is False
    )
    # Inactive project fails closed.
    closed_proj, _ = _team_world(scope, project={"status": "archived"})
    assert (
        private_drafts.team_reversible_t0_eligible(
            closed_proj, scope, SKILL, "work.task.assign", {}, model_version=MODEL
        )
        is False
    )
    # Isolated subtask never qualifies.
    isolated_scope = _scope(isolation="subtask")
    isolated_session, _ = _team_world(isolated_scope)
    assert (
        private_drafts.team_reversible_t0_eligible(
            isolated_session, isolated_scope, SKILL, "work.task.assign", {}, model_version=MODEL
        )
        is False
    )


@pytest.mark.parametrize(
    "enablement",
    [{"enabled": False}, {"quality_paused": True}, {"qualification_revoked": True}],
)
def test_p246_team_reversible_t0_honors_admin_switches(enablement):
    scope = _scope()
    session, _ = _team_world(scope, enablement=enablement)
    assert (
        private_drafts.team_reversible_t0_eligible(
            session, scope, SKILL, "work.task.assign", {}, model_version=MODEL
        )
        is False
    )


def test_p246_tracking_report_issue_supports_assignee_due_date_and_related_object():
    minimal = tracking.ReportIssue(
        kind="issue", request_key=uuid4(), source="test", description="样件漏气"
    )
    assert minimal.assignee_id is None
    assert minimal.due_date is None
    assert minimal.related_object is None

    assignee = uuid4()
    full = tracking.ReportIssue(
        kind="issue",
        request_key=uuid4(),
        source="tool_trial",
        description="T1 试模尺寸超差",
        assignee_id=assignee,
        due_date="2027-06-15",
        related_object="EVT 样件 #3",
    )
    assert full.assignee_id == assignee
    assert full.due_date == "2027-06-15"
    assert full.related_object == "EVT 样件 #3"

    with pytest.raises(ValidationError):
        tracking.ReportIssue(
            kind="issue",
            request_key=uuid4(),
            source="test",
            description="日期非法",
            due_date="2027/06/15",
        )


def test_p246_boards_receive_placed_in_do_and_notifications_registered():
    assert boards.BOARD_OF["receive"] == "do"
    assert "g0.open_item.assigned" in notification_service.REASON_LABELS
    assert "issue.reported" in notification_service.REASON_LABELS
    assert common_group_batch(None, None, None, []) == {}

    open_item_id = str(uuid4())
    open_body = notification_service._subject_text(
        None,
        None,
        NS(
            subject_kind="project",
            reason="g0.open_item.assigned",
            latest={"open_item_id": open_item_id, "title": "确定重量目标值（G0 遗留）"},
        ),
        {},
    )
    assert open_body["title"] == "确定重量目标值（G0 遗留）"
    assert open_body["target"] == {
        "view": "tasks",
        "subject_type": "open_item",
        "subject_id": open_item_id,
    }

    issue_id = str(uuid4())
    issue_body = notification_service._subject_text(
        None,
        None,
        NS(
            subject_kind="project",
            reason="issue.reported",
            latest={
                "issue_id": issue_id,
                "description": "T1 试模尺寸超差",
                "related_object": "EVT 样件 #3",
            },
        ),
        {},
    )
    assert issue_body["title"] == "T1 试模尺寸超差"
    assert issue_body["snippet"] == "EVT 样件 #3"
    assert issue_body["target"] == {
        "view": "issues",
        "subject_type": "issue",
        "subject_id": issue_id,
    }

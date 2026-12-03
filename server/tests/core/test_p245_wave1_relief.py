"""P245 Wave 1 regression tests: freeze item_id fix, readable_material, run_failure, work relief."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.agent.session import run_failure
from pdos_next.domain.categories.preproject.proposal_views import maturity
from pdos_next.domain.categories.products import freeze
from pdos_next.domain.projects.work import rules
from pdos_next.domain.projects.work.constants import ASSIGN, CREATE, REVIEW, START, STATUS, SUBMIT
from pdos_next.domain.projects.work.schemas import PAYLOADS, TaskSnapshot
from pdos_next.errors import DomainError


def test_freeze_maturity_handles_specs_without_item_id():
    doc = {
        "items": [
            {
                "kind": "spec",
                "content": {
                    "key": "noise_level",
                    "parameter": "工作噪声",
                    "value_type": "number",
                    "value": "75",
                    "unit": "dB(A)",
                    "availability": "known",
                    "item_status": "expert_pending",
                },
            }
        ]
    }
    result = maturity(doc)
    assert len(result["freeze_blockers"]) == 1
    assert result["required_dispositions"][0]["subject_id"] == "noise_level"


def test_readable_material_degrades_unexpected_errors_and_preserves_domain_error(monkeypatch):
    def boom(*_a, **_kw):
        raise KeyError("item_id")

    monkeypatch.setattr(freeze, "material", boom)
    with pytest.raises(DomainError) as err:
        freeze.readable_material(None, None, uuid4(), uuid4())
    assert err.value.code == "SOURCE_UNAVAILABLE"
    assert err.value.status == 503
    assert "规格核对信息暂时读不出来" in err.value.message

    def domain_deny(*_a, **_kw):
        raise DomainError("FORBIDDEN_SCOPE", "无权查看", 403)

    monkeypatch.setattr(freeze, "material", domain_deny)
    with pytest.raises(DomainError) as denied:
        freeze.readable_material(None, None, uuid4(), uuid4())
    assert denied.value.status == 403


def test_run_failure_describe_includes_run_id_and_honest_internal_error():
    rid = uuid4()
    run = SimpleNamespace(id=rid, state="failed", error_code="INTERNAL_ERROR", result={})
    view = run_failure.describe(run)
    assert view["run_id"] == str(rid)
    assert view["retry"] is False
    assert "系统错误" in view["cause"]
    assert "运行编号" in view["next_step"]


def test_work_p245_optional_sources_reason_return_guard_and_direct_start():
    project_id, owner, assignee = uuid4(), uuid4(), uuid4()
    at = datetime.now(UTC)

    created_payload = PAYLOADS[CREATE](
        project_id=project_id,
        title="手工建任务",
        goal="无来源无理由直接建任务",
        outcomes=[{"key": "doc", "text": "交付说明", "required": True}],
    )
    assert created_payload.sources == ()
    assert created_payload.reason == "页面办理"

    assigned = TaskSnapshot(
        task_id=uuid4(),
        revision=2,
        state="assigned",
        title="声学验证",
        goal="确认噪声",
        outcomes=[{"key": "doc", "text": "测试结果", "required": True}],
        assignee_id=assignee,
        recipient_id=owner,
    )
    start_payload = PAYLOADS[START](
        project_id=project_id,
        task={"id": assigned.task_id, "revision": 2},
        original_timezone="Asia/Shanghai",
        actual_at=at,
    )
    started = rules.transition(START, start_payload, current=assigned, actor_id=assignee, at=at)
    assert started.state == "in_progress" and started.actual_start is not None

    submit_payload = PAYLOADS[SUBMIT](
        project_id=project_id,
        task={"id": started.task_id, "revision": 3},
        original_timezone="Asia/Shanghai",
        actual_at=at,
        results=[{"key": "doc", "text": "已完成实测 73 dB(A)", "status": "present"}],
    )
    assert submit_payload.results[0].sources == ()

    # Accepted review allows default reason; returned review still requires an explicit reason.
    ok_review = PAYLOADS[REVIEW](
        project_id=project_id,
        task={"id": started.task_id, "revision": 4},
        original_timezone="Asia/Shanghai",
        actual_at=at,
        decision="accepted",
        checks=[{"key": "doc", "decision": "accepted"}],
    )
    assert ok_review.reason == "页面办理" and ok_review.checks[0].reason == "页面办理"
    with pytest.raises(ValidationError, match="退回成果时须写明原因"):
        PAYLOADS[REVIEW](
            project_id=project_id,
            task={"id": started.task_id, "revision": 4},
            original_timezone="Asia/Shanghai",
            actual_at=at,
            decision="returned",
            checks=[{"key": "doc", "decision": "rejected"}],
        )

    status_payload = PAYLOADS[STATUS](
        project_id=project_id,
        fact_summary="本周完成声学实测",
        next_steps="进入结构定型",
    )
    assert status_payload.sources == () and status_payload.reason == "页面办理"
    assign_payload = PAYLOADS[ASSIGN](
        project_id=project_id,
        task={"id": assigned.task_id, "revision": 1},
        assignee_id=assignee,
        recipient_id=owner,
    )
    assert assign_payload.sources == () and assign_payload.reason == "页面办理"

"""D712 batch 2 on real PostgreSQL: project work commands that their page first normalizes
through ``inputs()`` become durable generic candidates (no model calls).

For each command the candidate must freeze exactly what the page would send after its own
``project-work/inputs`` step (complete reads and normalized payload), then preview and save
with one confirmation as the requester, and read back as adopted with its own receipt.
"""

from copy import deepcopy
from datetime import timedelta
from uuid import UUID

import pytest
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from sqlalchemy import func, select

from pdos_next.agent.domain_bindings import domain_candidates, generic_candidates
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.bindings import execution_key
from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.models import now
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE, REVIEW, START, SUBMIT
from pdos_next.errors import DomainError
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for

GROUPS = {
    "work.task.accept": ("delivery",),
    "work.task.review": ("delivery",),
    "work.commitment.review": ("delivery",),
    "work.commitment.accept": ("delivery",),
    "work.task.assign": ("plan",),
    "work.task.revise": ("plan",),
}


def _run(work, operation):
    f = fixture(
        work.setup, project_id=work.project_id, skill_key="work_management",
        tool_groups=GROUPS[operation],
    )
    f.store = KernelStore(work.setup.engine)
    return f


def _prepare(work, f, operation, arguments, key=None):
    if key is None:
        source = model_for(f, operation, arguments)
        key = execution_key(f.scope.run_id, source.model_call_id, 0)
    bootstrap = Bootstrap(work.setup.engine)
    bootstrap.route = lambda *_: f.route
    return bootstrap.prepare_candidate(f.scope, f.registry.get(operation), deepcopy(arguments), key)


def _feed(work, f):
    setup = work.setup
    ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    with flow.scoped(work) as session:
        run = session.get(AgentRun, f.scope.run_id)
        return domain_candidates.read(session, ctx, run)["items"]


def _events(work, f):
    with flow.scoped(work) as session:
        return session.scalar(
            select(func.count()).select_from(AgentEvent).where(
                AgentEvent.run_id == f.scope.run_id,
                AgentEvent.body["type"].astext == "domain_candidate",
            )
        )


def _adopt(work, operation, arguments):
    """Draft as 小Pai, compare with the page's own inputs, then confirm once as the person."""
    f = _run(work, operation)
    prepared = _prepare(work, f, operation, arguments)
    assert prepared["state"] == "candidate" and prepared["requires_human"] is True
    command = prepared["command"]
    assert prepared["event_id"] == str(generic_candidates._event_id(command["command_id"]))
    page, _ = flow.inputs(work, operation, arguments)
    # The frozen candidate is exactly what the page sends after its inputs() step.
    assert command["source_read_set"] == page["source_read_set"] and command["source_read_set"]
    assert command["payload"] == page["payload"]
    # Idempotent replay of the same model call: same event and command, no duplicate.
    again = _prepare(work, f, operation, arguments, key=command["idempotency_key"])
    assert again["event_id"] == prepared["event_id"] and again["command"] == command
    assert _events(work, f) == 1
    [item] = _feed(work, f)
    assert item["kind"] == "generic" and item["state"] == "pending"
    assert item["summary"]["label"] == generic_candidates.OPERATION_LABELS[operation]
    assert item["command"] == command
    confirmed = flow.preview(work, command)
    response = flow.send(work, confirmed)
    assert response.status_code == 200, response.text
    receipt = response.json()
    assert receipt["operation"] == operation
    [after] = _feed(work, f)
    assert after["state"] == "adopted" and after["receipt"]["id"] == receipt["id"]
    return receipt


def _results(work):
    return [{"key": "report", "text": "报告已交", "status": "present", "sources": [work.source]}]


def _created(work):
    created = flow.execute(work, CREATE, flow.payload(
        work, title="泵测报告", goal="交付可核对的泵测报告",
        outcomes=[{"key": "report", "text": "泵测报告", "required": True}], plan_task=None,
    ))[1]
    work.task_id = UUID(created["result"]["task_id"])
    return flow.task(work, "proposed")


def test_task_assign_revise_accept_and_review_candidates_save_like_the_page(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    proposed = _created(work)
    # 分派 as a candidate, then 修订 on the new revision.
    _adopt(work, ASSIGN, flow.payload(
        work, task=proposed, assignee_id=str(setup.human), recipient_id=str(setup.peer),
        reason="按讨论把泵测报告分派给本人",
    ))
    assigned = flow.task(work, "assigned")
    _adopt(work, "work.task.revise", flow.payload(
        work, task=assigned, action="edit", title="泵测报告（含噪音）",
        goal="交付可核对的泵测报告和噪音数据",
        outcomes=[{"key": "report", "text": "泵测报告", "required": True}],
        reason="补充噪音数据要求",
    ))
    revised = flow.task(work, "assigned")
    assert revised["revision"] > assigned["revision"]
    # 承接 as a candidate.
    _adopt(work, ACCEPT, flow.payload(work, task=revised, reason="本人承接泵测报告"))
    accepted = flow.task(work, "accepted")
    # 个人承诺确认 as a candidate: the assignee promises the report to the peer.
    _adopt(work, "work.commitment.accept", flow.payload(
        work, task=accepted, recipient_id=str(setup.peer), outcome_keys=["report"],
        promised_at=(now() + timedelta(days=2)).isoformat(), original_timezone=flow.TIMEZONE,
        calendar_id=None, replaces=None, reason="本人承诺两天内交报告",
    ))
    assert len(flow.workspace(work)["commitments"]) == 1
    accepted = flow.task(work, "accepted")
    # Start and submit go through the page here (progress-intake candidates cover those);
    # acceptance by the recipient is the next test.
    flow.execute(work, START, flow.payload(work, task=accepted, **flow.clock_fields()))
    flow.execute(work, SUBMIT, flow.payload(
        work, task=flow.task(work, "in_progress"), **flow.clock_fields(),
        results=_results(work),
    ))
    assert flow.task(work, "submitted")


def test_task_review_and_commitment_review_are_separate_candidates_and_receipts(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    proposed = _created(work)
    flow.execute(work, ASSIGN, flow.payload(
        work, task=proposed, assignee_id=str(setup.peer), recipient_id=str(setup.human),
    ))
    flow.execute(work, ACCEPT, flow.payload(
        work, task=flow.task(work, "assigned"),
        promise={"promised_at": (now() + timedelta(days=3)).isoformat(),
                 "original_timezone": flow.TIMEZONE},
    ), actor=setup.peer)
    flow.execute(work, START, flow.payload(
        work, task=flow.task(work, "accepted"), **flow.clock_fields(),
    ), actor=setup.peer)
    flow.execute(work, SUBMIT, flow.payload(
        work, task=flow.task(work, "in_progress"), **flow.clock_fields(),
        results=_results(work),
    ), actor=setup.peer)
    submitted = flow.task(work, "submitted")
    checks = [{"key": "report", "decision": "accepted", "reason": "报告与原件一致"}]

    # A stale task revision is refused at drafting time and records nothing.
    stale = _run(work, REVIEW)
    with pytest.raises(DomainError):
        _prepare(work, stale, REVIEW, flow.payload(
            work, task={**submitted, "revision": submitted["revision"] - 1}, decision="accepted",
            **flow.clock_fields(), checks=checks,
        ))
    assert _events(work, stale) == 0

    _adopt(work, REVIEW, flow.payload(
        work, task=submitted, decision="accepted", **flow.clock_fields(), checks=checks,
        reason="报告与原件一致，验收通过",
    ))
    completed = flow.task(work, "completed")
    view = setup.client.get(
        flow.root(work) + f"/project-work/fulfillment?project_id={work.project_id}",
        headers=flow.headers(work),
    )
    assert view.status_code == 200, view.text
    [row] = view.json()["commitments"]
    assert row["recipient_id"] == str(setup.human) and row["fulfillment"]["state"] == "open"
    assert row["task"]["revision"] == completed["revision"]
    receipt = _adopt_fulfillment(work, {
        "project_id": str(work.project_id),
        "commitment": {"id": row["id"], "revision": row["revision"]},
        "task": {"id": row["task"]["id"], "revision": row["task"]["revision"]},
        "submission": {"id": row["submission"]["id"], "revision": row["submission"]["revision"]},
        "expected_review_revision": row["fulfillment"]["revision"],
        "decision": "accepted",
        "checks": checks,
        "sources": row["sources"] or [work.source],
        "reason": "随任务验收确认承诺已履行",
    })
    after = setup.client.get(
        flow.root(work) + f"/project-work/fulfillment?project_id={work.project_id}",
        headers=flow.headers(work),
    ).json()["commitments"][0]
    assert after["fulfillment"]["state"] == "fulfilled"
    assert after["fulfillment"]["review"]["receipt_id"] == receipt["id"]


def _adopt_fulfillment(work, arguments):
    operation = "work.commitment.review"
    f = _run(work, operation)
    prepared = _prepare(work, f, operation, arguments)
    command = prepared["command"]
    page = flow.cmd(work.setup, operation, deepcopy(arguments))
    response = work.setup.client.post(
        flow.root(work) + "/project-work/fulfillment/inputs", headers=flow.headers(work), json=page,
    )
    assert response.status_code == 200, response.text
    assert command["source_read_set"] == response.json()["required_source_read_set"]
    assert command["payload"] == response.json()["payload"]
    [item] = _feed(work, f)
    assert item["kind"] == "generic" and item["summary"]["label"] == "核对承诺履行"
    confirmed = flow.preview(work, command)
    saved = flow.send(work, confirmed)
    assert saved.status_code == 200, saved.text
    [after] = _feed(work, f)
    assert after["state"] == "adopted"
    return saved.json()

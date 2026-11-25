"""Isolated PG integration & security tests for D675 my_work.read."""

# ruff: noqa: F811 - imported fixtures intentionally register their dependency tree

from uuid import UUID, uuid4

import pytest
from g0_fixture import read_proposal, run_command
from projects.discussions_pg.test_handover_and_tasks import private_work  # noqa: F401
from projects.fulfillment_pg import test_workflow as fulfillment
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import (
    original_security_work,  # noqa: F401
    work,  # noqa: F401
)
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.personal_work_reads import PersonalWorkReads
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.session.run_store import KernelStore, create_run
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Grant, Principal
from pdos_next.core.service import Context
from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, COMMIT, CREATE, START, SUBMIT
from pdos_next.errors import DomainError


def _open_run(
    work,
    *,
    requester_id,
    category_id=None,
    product_id=None,
    project_id=None,
    private_context=False,
    data_categories=("internal",),
):
    setup = work.setup
    with Session(setup.admin) as s, s.begin():
        writer = s.query(Principal).filter(
            Principal.tenant_id == setup.tenant,
            Principal.kind == "agent",
            Principal.active.is_(True),
        ).first()
        if writer is None:
            writer = Principal(
                id=uuid4(), tenant_id=setup.tenant, name="小Pai", kind="agent", active=True
            )
            s.add(writer)
            s.flush()
        if category_id is not None:
            existing = s.query(Grant).filter(
                Grant.tenant_id == setup.tenant,
                Grant.category_id == category_id,
                Grant.principal_id == writer.id,
            ).first()
            if existing is None:
                s.add(
                    Grant(
                        id=uuid4(),
                        tenant_id=setup.tenant,
                        category_id=category_id,
                        principal_id=writer.id,
                        can_write=True,
                        product_manager=False,
                    )
                )
        writer_id = writer.id

    with tenant_session(
        setup.engine,
        setup.tenant,
        actor_id=requester_id,
        requester_id=requester_id,
        category_id=category_id,
    ) as s:
        ctx = Context(setup.tenant, requester_id, requester_id, category_id=category_id)
        run = create_run(
            s,
            ctx,
            goal="我有什么任务没完成？",
            writer_id=writer_id,
            intent_key=f"d675:{uuid4()}",
            product_id=product_id,
            project_id=project_id,
            private_context=private_context,
            data_categories=data_categories,
        )
        run.state = "running"
        s.flush()
        scope = RunScope(
            tenant_id=run.tenant_id,
            category_id=run.category_id,
            product_id=run.product_id,
            run_id=run.id,
            session_id=run.session_id,
            requester_id=run.requester_id,
            writer_id=run.writer_id,
            project_id=run.project_id,
            private_context=run.private_context,
            data_categories=frozenset(run.data_categories),
        )
    store = KernelStore(setup.engine)
    return scope, PersonalWorkReads(store, None)


def test_personal_work_read_aggregates_tasks_promises_attention_and_isolates_peers(work):
    def step(operation, *, actor=None, **fields):
        return flow.execute(work, operation, flow.payload(work, **fields), actor=actor)[1]

    # Task 1: assigned to peer -> accepted -> promised -> started (in_progress)
    t1 = step(
        CREATE,
        title="EVT 结构件图纸冻结",
        goal="冻结 EVT 外壳图纸",
        outcomes=[{"key": "cad", "text": "3D 图纸", "required": True}],
        plan_task=None,
    )
    t1_id = UUID(t1["result"]["task_id"])
    t1_assigned = step(
        ASSIGN,
        task=fulfillment._task_ref(t1),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )
    t1_accepted = step(ACCEPT, task=fulfillment._task_ref(t1_assigned), actor=work.setup.peer)
    step(
        COMMIT,
        task=fulfillment._task_ref(t1_accepted),
        actor=work.setup.peer,
        recipient_id=str(work.setup.human),
        outcome_keys=["cad"],
        promised_at=None,
        original_timezone="Asia/Shanghai",
        calendar_id=None,
        replaces=None,
    )
    step(
        START, task=fulfillment._task_ref(t1_accepted), actor=work.setup.peer, **flow.clock_fields()
    )

    # Task 2: assigned to peer (stays in receive queue)
    t2 = step(
        CREATE,
        title="DVT 样机包装确认",
        goal="确认包装方案",
        outcomes=[{"key": "pack", "text": "包装单", "required": True}],
        plan_task=None,
    )
    t2_id = UUID(t2["result"]["task_id"])
    t2_assigned = step(
        ASSIGN,
        task=fulfillment._task_ref(t2),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )

    # Task 3: assigned to peer -> accepted -> started -> submitted (waiting human verify)
    t3 = step(
        CREATE,
        title="EMC 预扫报告提交",
        goal="提交预扫报告",
        outcomes=[{"key": "emc", "text": "EMC 报告", "required": True}],
        plan_task=None,
    )
    t3_id = UUID(t3["result"]["task_id"])
    t3_assigned = step(
        ASSIGN,
        task=fulfillment._task_ref(t3),
        assignee_id=str(work.setup.peer),
        recipient_id=str(work.setup.human),
    )
    t3_accepted = step(ACCEPT, task=fulfillment._task_ref(t3_assigned), actor=work.setup.peer)
    t3_started = step(
        START, task=fulfillment._task_ref(t3_accepted), actor=work.setup.peer, **flow.clock_fields()
    )
    step(
        SUBMIT,
        task=fulfillment._task_ref(t3_started),
        actor=work.setup.peer,
        **flow.clock_fields(),
        results=[{"key": "emc", "text": "预扫通过", "status": "present", "sources": [work.source]}],
    )

    # Proposal G0 review assigned to peer (decide queue)
    prop, _ = run_command(
        work.setup,
        "proposal.create",
        {
            "title": "新款扫地机立项提案",
            "entry_kind": "new_product",
            "brief": "G0 评审",
            "groups": {
                "items": [
                    {"kind": "section", "content": {"key": "worth_it", "text": "立项价值"}},
                    {"kind": "option", "content": {"name": "立项开发", "kind": "new"}},
                    {"kind": "option", "content": {"name": "暂缓", "kind": "do_nothing"}},
                ]
            },
        },
    )
    prop_id = prop["subject_id"]
    before = read_proposal(work.setup, prop_id)
    run_command(
        work.setup,
        "proposal.g0.submit",
        {
            "proposal_id": prop_id,
            "expected_revision": before["revision"],
            "reviewer_id": str(work.setup.peer),
        },
        revision=before["revision"],
    )

    # Proposal starts private: non-private personal run excludes it and flags exclusion.
    peer_scope, peer_port = _open_run(work, requester_id=work.setup.peer)
    before_share = peer_port.call(peer_scope, {"queue": "decide"})
    assert before_share["total_records"] == 0 and before_share["private_items_excluded"] is True

    # Share the proposal to the category so non-private runs can inspect the pending G0 review.
    submitted_prop = read_proposal(work.setup, prop_id)
    run_command(
        work.setup,
        "proposal.share",
        {
            "proposal_id": prop_id,
            "expected_revision": submitted_prop["revision"],
            "visibility": "category",
            "audience_ids": [],
            "deidentified_confirmed": True,
        },
        revision=submitted_prop["revision"],
    )

    # Peer sees active tasks (t1 + t3), receive (t2), commitments (t1), and decide (G0).
    peer_all = peer_port.call(peer_scope, {})
    assert peer_all["principal_id"] == str(work.setup.peer)
    assert peer_all["summary"]["tasks"] == 2
    assert {item["task"]["id"] for item in peer_all["buckets"]["tasks"]["items"]} == {
        str(t1_id),
        str(t3_id),
    }
    assert peer_all["summary"]["receive"] == 1
    assert peer_all["buckets"]["receive"]["items"][0]["source"]["id"] == str(t2_id)
    assert peer_all["summary"]["commitments"] == 1
    assert peer_all["buckets"]["commitments"]["items"][0]["task"]["id"] == str(t1_id)
    assert peer_all["summary"]["received"] == 0
    assert peer_all["summary"]["decide"] == 1
    assert peer_all["buckets"]["decide"]["items"][0]["source"]["id"] == prop_id
    assert peer_all["private_items_excluded"] is False

    # Human sees only own queues (received t1, verify t3), never peer's tasks or G0 reviews.
    human_scope, human_port = _open_run(work, requester_id=work.setup.human)
    human_all = human_port.call(human_scope, {})
    assert human_all["principal_id"] == str(work.setup.human)
    assert human_all["summary"]["tasks"] == 0
    assert human_all["summary"]["receive"] == 0
    assert human_all["summary"]["commitments"] == 0
    assert human_all["summary"]["received"] == 1
    assert human_all["buckets"]["received"]["items"][0]["task"]["id"] == str(t1_id)
    assert human_all["summary"]["verify"] == 1
    assert human_all["buckets"]["verify"]["items"][0]["source"]["id"] == str(t3_id)
    assert human_all["summary"]["decide"] == 0

    # Pagination works cleanly on single queue ("tasks" has 2 items for peer).
    page1 = peer_port.call(peer_scope, {"queue": "tasks", "page_size": 1})
    assert page1["total_records"] == 2 and page1["has_more"] is True and page1["next_cursor"]
    page2 = peer_port.call(
        peer_scope, {"queue": "tasks", "page_size": 1, "cursor": page1["next_cursor"]}
    )
    assert (
        page2["total_records"] == 2
        and page2["has_more"] is False
        and page2["next_cursor"] is None
    )
    assert {page1["items"][0]["id"], page2["items"][0]["id"]} == {str(t1_id), str(t3_id)}

    # Category narrowing in personal run works; non-matching category returns 0.
    narrowed = peer_port.call(peer_scope, {"queue": "tasks", "category_id": str(uuid4())})
    assert narrowed["total_records"] == 0 and narrowed["items"] == []
    # Forged cursor from another category is refused.
    with pytest.raises(DomainError) as bad_cursor:
        peer_port.call(
            peer_scope,
            {"queue": "tasks", "category_id": str(uuid4()), "cursor": page1["next_cursor"]},
        )
    assert bad_cursor.value.code == "FORBIDDEN_SCOPE"

    # Restore succeeds when unchanged and raises SOURCE_STALE after a task changes state.
    assert peer_port.restore(
        peer_scope, {"queue": "receive"}, peer_port.call(peer_scope, {"queue": "receive"})
    )
    before_receive = peer_port.call(peer_scope, {"queue": "receive"})
    step(ACCEPT, task=fulfillment._task_ref(t2_assigned), actor=work.setup.peer)
    with pytest.raises(DomainError) as stale:
        peer_port.restore(peer_scope, {"queue": "receive"}, before_receive)
    assert stale.value.code == "SOURCE_STALE"


def test_personal_work_read_respects_private_context_and_category_scope_bounds(private_work):
    def step(operation, *, actor=None, **fields):
        return flow.execute(
            private_work, operation, flow.payload(private_work, **fields), actor=actor
        )[1]

    created = step(
        CREATE,
        title="私密项目核心 BOM 核对",
        goal="核对私密项目 BOM",
        outcomes=[{"key": "bom", "text": "BOM 表", "required": True}],
        plan_task=None,
    )
    task_id = UUID(created["result"]["task_id"])
    assigned = step(
        ASSIGN,
        task=fulfillment._task_ref(created),
        assignee_id=str(private_work.setup.human),
        recipient_id=str(private_work.setup.human),
    )
    step(ACCEPT, task=fulfillment._task_ref(assigned), actor=private_work.setup.human)

    # Non-private personal run excludes private tasks and flags private_items_excluded=True.
    public_scope, public_port = _open_run(
        private_work, requester_id=private_work.setup.human, private_context=False
    )
    public_result = public_port.call(public_scope, {"queue": "tasks"})
    assert public_result["total_records"] == 0
    assert public_result["items"] == []
    assert public_result["private_items_excluded"] is True

    # Private personal run includes the owner's private task cleanly.
    private_scope, private_port = _open_run(
        private_work, requester_id=private_work.setup.human, private_context=True
    )
    private_result = private_port.call(private_scope, {"queue": "tasks"})
    assert private_result["total_records"] == 1
    assert private_result["items"][0]["task"]["id"] == str(task_id)
    assert private_result["private_items_excluded"] is False

    # Category-bound run refuses widening to another category.
    cat_scope, cat_port = _open_run(
        private_work,
        requester_id=private_work.setup.human,
        category_id=private_work.setup.category,
        private_context=True,
    )
    assert cat_port.call(cat_scope, {"queue": "tasks"})["total_records"] == 1
    with pytest.raises(DomainError) as expanded:
        cat_port.call(cat_scope, {"queue": "tasks", "category_id": str(uuid4())})
    assert expanded.value.code == "FORBIDDEN_SCOPE"

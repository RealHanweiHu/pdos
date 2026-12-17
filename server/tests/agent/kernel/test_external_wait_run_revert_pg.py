# ruff: noqa: F811 -- pytest imports fixtures by name
"""P276 / D935 on real PostgreSQL: real whole-run undo for ``work.external_wait.record``.

A run that creates an external wait through the real ``DomainCommands.execute`` path
(without prior T2 qualification, via ``private_drafts.RULES``) is reverted through the real
``ai.run.revert`` preview + human T1 confirmation command.

Verified invariants:
1. Undo removes ``ExternalWaitCurrent`` while keeping ``ExternalWaitVersion`` and
   ``Receipt`` as immutable history.
2. After undo, the wait is absent from EVERY reader: external-waits page, project overview
   (actions + overdue waits), blocked-task derivation, ``figures.agree("tasks", ...)`` across
   page overview + work page + 小Pai ``work.task.read``, personal attention prompts,
   automation overdue exceptions, ``personal_inbox_reminders`` SQL view, and 小Pai
   ``work.external_wait.read`` (both list and direct ``wait_id`` lookup).
3. A second undo is refused (409). A non-requester cannot revert (403).
4. A later human receipt on the wait blocks undo with 409 ``UNDO_BLOCKED_BY_DEPENDENCY``.
5. A run that only modified a pre-existing wait is refused with 409
   ``UNDO_BLOCKED_BY_DEPENDENCY`` (no restore).
6. Any other row referencing the wait blocks undo with 409 ``UNDO_BLOCKED_BY_DEPENDENCY``:
   (a) another external wait with ``replaces`` referencing the wait id in JSONB,
   (b) a ``work_task_versions`` row referencing the wait id in JSONB (task-reference case),
   (c) an ``inbox_states`` reminder row targeting the wait id.
7. Direct SQL ``DELETE FROM external_wait_currents`` outside a same-transaction
   ``ai.run.revert`` is rejected by the deferred DB constraint trigger.
8. A run that creates AND updates the same wait (rev 1 + rev 2 in one run) reverts cleanly.
"""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from datetime import timedelta
from queue import Queue
from threading import Event
from time import monotonic
from uuid import UUID, uuid4

import pytest
from projects.external_wait_pg.test_workflow import (
    create_record,
    details_record,
)
from projects.external_wait_pg.test_workflow import execute as human_record_wait
from projects.external_wait_pg.test_workflow import (
    workspace as wait_workspace,
)
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_due_dates_pg import _assign, _create
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings import private_drafts
from pdos_next.agent.domain_bindings.domain_adapter import DomainCommands
from pdos_next.agent.domain_bindings.project_work_reads import (
    ExternalWaitReadInput,
    ProjectWorkReads,
    TaskReadInput,
)
from pdos_next.agent.kernel.bindings import SkillBinding, WriteSource, execution_key
from pdos_next.agent.kernel.disclosure import disclosure_digest
from pdos_next.agent.session.model_binding import ModelBinding
from pdos_next.agent.session.models import (
    AgentEvent,
    AgentRun,
    AgentSession,
    AgentToolCall,
    TenantSkillEnablement,
)
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.contracts import Command
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Claim, Product, Receipt, now
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import digest, execute
from pdos_next.domain import figures
from pdos_next.domain.automations import template_attention
from pdos_next.domain.my_work.inbox.models import InboxState
from pdos_next.domain.my_work.inbox.service import SaveState, save_state
from pdos_next.domain.projects.external_wait.models import (
    OPERATION,
    ExternalWaitCurrent,
    ExternalWaitVersion,
)
from pdos_next.domain.projects.work import owner as work_owner
from pdos_next.errors import DomainError
from tests.agent.kernel.test_execution_binding import ledger

SKILL_KEY = "work_management"


def _agent_wait_run(work, calls: list[dict], *, requester_id=None, claim=False, commitment=False):
    """Execute one or more ``work.external_wait.record`` calls in a real exempt T0 AI run."""
    setup = work.setup
    requester = requester_id or setup.human
    f = ledger()
    f.scope = replace(
        f.scope,
        tenant_id=setup.tenant,
        category_id=setup.category,
        requester_id=requester,
        writer_id=setup.agent,
        product_id=setup.product,
        project_id=work.project_id,
        trigger="conversation",
    )
    skill = f.catalog._skills[SKILL_KEY]
    bound = SkillBinding(
        key=skill.key,
        version=skill.version,
        digest=skill.digest,
        load_event_id=uuid4(),
        tool_groups=("followup",),
    )
    skills = [bound]
    visible = skill.visible_operations(("followup",))
    writes = [(OPERATION, bound, args) for args in calls]
    if claim:
        research = f.catalog._skills["public_research"]
        research_binding = SkillBinding(
            key=research.key,
            version=research.version,
            digest=research.digest,
            load_event_id=uuid4(),
        )
        skills.append(research_binding)
        visible = visible | research.visible_operations()
        writes.append(
            (
                "evidence.claim.record",
                research_binding,
                {
                    "source": {
                        "kind": "artifact",
                        "id": work.source["id"],
                        "version": 1,
                        "locator": "line:1",
                        "quote": flow.SOURCE_LINE,
                    },
                    "nature": "inferred",
                    "availability": "known",
                    "content": {"text": "Independent inference from the original source"},
                },
            )
        )
    binding = ModelBinding(
        model_version=f.route.version,
        model_route_digest=f.route.digest,
        tool_definitions_digest=disclosure_digest(f.registry, "main", visible, f.scope),
        prompt_digest=digest("prefix"),
        isolation="main",
        cancel_epoch=0,
        loaded_skills=tuple(skills),
    )
    for name in ("tenant_id", "category_id", "requester_id", "writer_id", "product_id"):
        setattr(f.run, name, getattr(f.scope, name))
    f.run.project_id = work.project_id
    f.run.trigger, f.run.goal = "conversation", "Synthetic external wait revert test"
    f.run.intent_key, f.run.intent_digest = str(uuid4()), digest(str(uuid4()))
    f.run.read_sources = [
        {
            "artifact_id": str(work.source["id"]),
            "expected_revision": work.source["revision"],
            "product_id": str(setup.product),
        }
    ]
    f.run.versions = {
        "model_version": f.route.version,
        "model_route_digest": f.route.digest,
        "tool_definitions": {"main": binding.tool_definitions_digest},
        "prompt_prefixes": {"main": binding.prompt_digest},
    }
    f.model.tenant_id, f.model.call_key = setup.tenant, str(uuid4())
    f.model.input_digest = digest("synthetic wait provider request")
    f.model.execution_binding = binding.model_dump(mode="json")
    f.model.result = {
        "calls": [
            {"id": f"synthetic-{idx}", "name": operation, "arguments": arg}
            for idx, (operation, _, arg) in enumerate(writes)
        ]
    }
    with tenant_session(
        setup.admin,
        setup.tenant,
        actor_id=requester,
        requester_id=requester,
        category_id=setup.category,
    ) as session:
        session.expire_on_commit = False
        for loaded in skills:
            if (
                session.scalar(
                    select(TenantSkillEnablement).where(
                        TenantSkillEnablement.tenant_id == setup.tenant,
                        TenantSkillEnablement.skill_key == loaded.key,
                    )
                )
                is None
            ):
                session.add(
                    TenantSkillEnablement(
                        tenant_id=setup.tenant, skill_key=loaded.key, enabled=True
                    )
                )
        session.add(
            AgentSession(
                id=f.scope.session_id,
                tenant_id=setup.tenant,
                category_id=setup.category,
                product_id=setup.product,
                project_id=work.project_id,
                owner_id=requester,
            )
        )
        session.flush()
        session.add(f.run)
        session.flush()
        session.add(f.model)
        for sequence, loaded in enumerate(skills, 1):
            session.add(
                AgentEvent(
                    id=loaded.load_event_id,
                    tenant_id=setup.tenant,
                    run_id=f.scope.run_id,
                    sequence=sequence,
                    body={
                        "type": "skill_loaded",
                        "key": loaded.key,
                        "version": loaded.version,
                        "digest": loaded.digest,
                        "isolation": "main",
                    },
                )
            )

    adapter = DomainCommands(
        setup.engine, catalog=f.catalog, registry=f.registry, route=lambda *_: f.route
    )
    receipts = []
    for idx, (operation, loaded, arg) in enumerate(writes):
        source = WriteSource(skill=loaded, model_call_id=f.model.id, response_index=idx)
        receipts.append(
            adapter.execute(
                f.scope,
                operation,
                deepcopy(arg),
                execution_key(f.scope.run_id, f.model.id, idx),
                source=source,
            )
        )
    if commitment:
        second_args = _wait_args(
            work,
            {
                "action": "commitment",
                "promised_at": (now() + timedelta(days=5)).isoformat(),
                "text": "供方说明五天后回复",
                "original_timezone": "Asia/Shanghai",
            },
            wait={"id": receipts[0]["result"]["wait_id"], "revision": 1},
        )
        model2_id = uuid4()
        with tenant_session(
            setup.admin,
            setup.tenant,
            actor_id=setup.human,
            requester_id=setup.human,
            category_id=setup.category,
        ) as session:
            session.add(
                AgentToolCall(
                    id=model2_id,
                    tenant_id=setup.tenant,
                    run_id=f.scope.run_id,
                    call_key=str(uuid4()),
                    tool="model",
                    state="completed",
                    input_digest=digest("multi-rev call 1"),
                    execution_binding=binding.model_dump(mode="json"),
                    result={"calls": [{"id": "c1", "name": OPERATION, "arguments": second_args}]},
                )
            )
        receipts.append(
            adapter.execute(
                f.scope,
                OPERATION,
                deepcopy(second_args),
                execution_key(f.scope.run_id, model2_id, 0),
                source=WriteSource(skill=bound, model_call_id=model2_id, response_index=0),
            )
        )
    store = KernelStore(setup.engine)
    with store.transaction(f.scope, lock=True) as (_, row):
        row.state, row.result = "completed", {"synthetic_history": True}
    return f.scope, receipts


def _wait_args(work, record, *, wait=None):
    return {
        "project_id": str(work.project_id),
        "wait": wait,
        "sources": [deepcopy(work.source)],
        "reason": "按原文登记外部等待",
        "record": deepcopy(record),
    }


def _revert_preview(work, scope, *, actor=None):
    return work.setup.client.post(
        f"/v1/categories/{work.setup.category}/agent-runs/{scope.run_id}/revert-preview",
        headers=flow.headers(work, actor),
    )


def _revert_execute(work, command, *, actor=None):
    return work.setup.client.post(
        f"/v1/categories/{work.setup.category}/commands",
        headers=flow.headers(work, actor),
        json=command,
    )


def _overview(work):
    response = work.setup.client.get(
        flow.root(work) + f"/projects/{work.project_id}/overview",
        headers=flow.headers(work),
    )
    assert response.status_code == 200, response.text
    return response.json()


def _xiaopai_tasks(work):
    with flow.scoped(work) as session:
        project = work_owner.project(session, work.setup.ctx, work.setup.product, work.project_id)
        product = session.get(Product, work.setup.product)
        return ProjectWorkReads._read_tasks(
            None, session, work.setup.ctx, project, product, TaskReadInput(page_size=100), True
        )


def _xiaopai_waits(work, **kwargs):
    with flow.scoped(work) as session:
        project = work_owner.project(session, work.setup.ctx, work.setup.product, work.project_id)
        product = session.get(Product, work.setup.product)
        return ProjectWorkReads._read_waits(
            None,
            session,
            work.setup.ctx,
            project,
            product,
            ExternalWaitReadInput(page_size=100, **kwargs),
            True,
        )


def _attention_ids(work, *, actor=None):
    response = work.setup.client.get(
        "/v1/personal/attention", params={"queue": "external"}, headers=flow.headers(work, actor)
    )
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["items"]}


def _inbox_reminder_ids(work, *, actor=None):
    with flow.scoped(work, actor) as session:
        rows = (
            session.execute(
                text(
                    "SELECT id FROM public.personal_inbox_reminders "
                    "WHERE tenant_id=:t AND kind='external_check'"
                ),
                {"t": work.setup.tenant},
            )
            .scalars()
            .all()
        )
        return {str(value) for value in rows}


def _overdue_exception_ids(work):
    with flow.scoped(work) as session:
        _, items = template_attention.project_exceptions_with_count(
            session, work.setup.ctx, work.project_id
        )
        return {item["key"] for item in items if item["rule"] == "external_wait_overdue"}


def test_external_wait_run_revert_removes_wait_from_every_reader_and_figures_agree(work):
    verify_test_target(work.setup.admin)
    held = _assign(work, _create(work, now() + timedelta(days=20)), work.setup.human)
    # 10 days ago guarantees > WORKDAYS business days elapsed; using work.setup.peer as requester
    # triggers owner-escalation in automations/template_attention too.
    overdue_at = (now() - timedelta(days=10)).isoformat()
    record = {
        **create_record(),
        "title": "AI-created blocking supplier wait",
        "blocking": True,
        "next_check_at": overdue_at,
        "task": {"id": held["id"], "revision": held["revision"]},
    }
    scope, [receipt] = _agent_wait_run(
        work, [_wait_args(work, record)], requester_id=work.setup.peer
    )
    wait_id = UUID(receipt["result"]["wait_id"])

    # Before undo: every reader sees the wait and the blocked task agrees across surfaces.
    before_figures = figures.agree(
        "tasks",
        {
            "page.project_overview": _overview(work),
            "page.project_work": flow.workspace(work),
            "xiaopai.work_tasks": _xiaopai_tasks(work),
        },
    )
    assert before_figures["work.blocked"]["page.project_work"] == 1
    assert any(row["id"] == str(wait_id) for row in wait_workspace(work)["waits"])
    assert f"external_wait:{wait_id}" in _attention_ids(work, actor=work.setup.peer)
    assert f"external_wait_overdue:{wait_id}" in _overdue_exception_ids(work)
    assert str(wait_id) in _inbox_reminder_ids(work, actor=work.setup.peer)
    assert any(item["id"] == str(wait_id) for item in _xiaopai_waits(work)["items"])
    assert len(_xiaopai_waits(work, wait_id=wait_id)["items"]) == 1

    # Non-requester (even project owner) cannot revert another person's run.
    forbidden = _revert_preview(work, scope, actor=work.setup.human)
    assert forbidden.status_code == 403, forbidden.text

    # Requester previews and confirms ai.run.revert.
    preview = _revert_preview(work, scope, actor=work.setup.peer)
    assert preview.status_code == 200, preview.text
    command = preview.json()["command"]
    done = _revert_execute(work, command, actor=work.setup.peer)
    assert done.status_code == 200, done.text
    assert done.json()["result"]["external_wait_changes"] == [
        {"wait_id": str(wait_id), "removed_revision": 1, "status": "withdrawn"}
    ]

    # After undo: Current is gone, immutable version & receipt history stay, run is marked reverted.
    with Session(work.setup.admin) as admin:
        assert admin.get(AgentRun, scope.run_id).reverted_at is not None
        assert (
            admin.scalar(
                select(ExternalWaitCurrent).where(
                    ExternalWaitCurrent.tenant_id == work.setup.tenant,
                    ExternalWaitCurrent.wait_id == wait_id,
                )
            )
            is None
        )
        assert (
            admin.scalar(
                select(ExternalWaitVersion).where(
                    ExternalWaitVersion.tenant_id == work.setup.tenant,
                    ExternalWaitVersion.wait_id == wait_id,
                )
            )
            is not None
        )
        assert admin.get(Receipt, UUID(receipt["id"])) is not None

    # Every reader now excludes the undone wait, and figures.agree confirms work.blocked == 0.
    after_figures = figures.agree(
        "tasks",
        {
            "page.project_overview": _overview(work),
            "page.project_work": flow.workspace(work),
            "xiaopai.work_tasks": _xiaopai_tasks(work),
        },
    )
    assert after_figures["work.blocked"]["page.project_work"] == 0
    assert all(row["id"] != str(wait_id) for row in wait_workspace(work)["waits"])
    assert f"external_wait:{wait_id}" not in _attention_ids(work, actor=work.setup.peer)
    assert f"external_wait_overdue:{wait_id}" not in _overdue_exception_ids(work)
    assert str(wait_id) not in _inbox_reminder_ids(work, actor=work.setup.peer)
    assert all(item["id"] != str(wait_id) for item in _xiaopai_waits(work)["items"])
    with pytest.raises(DomainError) as missing:
        _xiaopai_waits(work, wait_id=wait_id)
    assert missing.value.code == "FORBIDDEN_SCOPE"
    ov = _overview(work)
    assert not [a for a in ov["actions"]["items"] if a["type"] == "external_wait"]
    assert not ov["risks"]["overdue_waits"]

    # Second undo is refused.
    second = _revert_preview(work, scope, actor=work.setup.peer)
    assert second.status_code == 409, second.text


def test_external_wait_later_human_receipt_blocks_run_revert(work):
    verify_test_target(work.setup.admin)
    scope, [receipt] = _agent_wait_run(work, [_wait_args(work, create_record())])
    wait_id = UUID(receipt["result"]["wait_id"])
    row = next(r for r in wait_workspace(work)["waits"] if r["id"] == str(wait_id))

    # Human updates the wait after the run.
    human_record_wait(
        work,
        details_record(row, title="Human refined supplier wait"),
        wait={"id": row["id"], "revision": row["revision"]},
    )

    refused = _revert_preview(work, scope)
    assert refused.status_code == 409, refused.text
    assert "UNDO_BLOCKED_BY_DEPENDENCY" in refused.text
    with Session(work.setup.admin) as admin:
        assert admin.get(AgentRun, scope.run_id).reverted_at is None
        cur = admin.scalar(
            select(ExternalWaitCurrent).where(
                ExternalWaitCurrent.tenant_id == work.setup.tenant,
                ExternalWaitCurrent.wait_id == wait_id,
            )
        )
        assert cur is not None and cur.revision == 2


def test_external_wait_run_modifying_preexisting_wait_is_refused(work, monkeypatch):
    verify_test_target(work.setup.admin)
    _, created = human_record_wait(work, create_record())
    wait_id = UUID(created["result"]["wait_id"])
    row = next(r for r in wait_workspace(work)["waits"] if r["id"] == str(wait_id))

    # AI run only appends a commitment on the pre-existing human wait (revision 2).
    commitment = {
        "action": "commitment",
        "promised_at": (now() + timedelta(days=3)).isoformat(),
        "text": "供方口头回复三天后给图纸",
        "original_timezone": "Asia/Shanghai",
    }
    arguments = _wait_args(work, commitment, wait={"id": row["id"], "revision": row["revision"]})
    # P290: 小Pai no longer writes it at all, because undoing the run could not put it back.
    with pytest.raises(DomainError) as denied:
        _agent_wait_run(work, [arguments])
    assert denied.value.reason == "QUALIFICATION_REQUIRED"
    assert next(r for r in wait_workspace(work)["waits"] if r["id"] == row["id"]) == row

    # The undo still refuses such a run, for what was written before that rule.
    monkeypatch.setattr(private_drafts, "refuses_direct", lambda *args, **kwargs: False)
    scope, _ = _agent_wait_run(work, [arguments])
    refused = _revert_preview(work, scope)
    assert refused.status_code == 409, refused.text
    assert "UNDO_BLOCKED_BY_DEPENDENCY" in refused.text
    with Session(work.setup.admin) as admin:
        assert admin.get(AgentRun, scope.run_id).reverted_at is None
        cur = admin.scalar(
            select(ExternalWaitCurrent).where(
                ExternalWaitCurrent.tenant_id == work.setup.tenant,
                ExternalWaitCurrent.wait_id == wait_id,
            )
        )
        assert cur is not None and cur.revision == 2


def test_external_wait_referenced_by_another_wait_blocks_run_revert(work):
    verify_test_target(work.setup.admin)
    scope, [receipt] = _agent_wait_run(work, [_wait_args(work, create_record())])
    wait_id = UUID(receipt["result"]["wait_id"])

    # A second wait references the first via ``replaces: {id, revision}`` in JSONB.
    human_record_wait(
        work,
        {
            **create_record(),
            "title": "Follow-up wait replacing the AI wait",
            "replaces": {"id": str(wait_id), "revision": 1},
        },
    )

    refused = _revert_preview(work, scope)
    assert refused.status_code == 409, refused.text
    assert "UNDO_BLOCKED_BY_DEPENDENCY" in refused.text


def test_external_wait_referenced_by_work_task_json_blocks_run_revert(work):
    """P276/D935 task-reference case: a task row referencing the wait id in JSONB blocks undo."""
    verify_test_target(work.setup.admin)
    scope, [receipt] = _agent_wait_run(work, [_wait_args(work, create_record())])
    wait_id = UUID(receipt["result"]["wait_id"])
    task = _create(work, now() + timedelta(days=10))

    # Simulate a task JSONB reference holding this wait id (under replica only to seed the ref).
    with tenant_session(
        work.setup.admin,
        work.setup.tenant,
        actor_id=work.setup.human,
        requester_id=work.setup.human,
        category_id=work.setup.category,
    ) as admin:
        admin.execute(text("SET LOCAL session_replication_role = replica"))
        admin.execute(
            text(
                "UPDATE public.work_task_versions "
                "SET body = body || jsonb_build_object('blocked_by_wait', "
                "jsonb_build_object('id', CAST(:wait_id AS text), 'revision', 1)) "
                "WHERE tenant_id = :t AND task_id = :task_id"
            ),
            {"wait_id": str(wait_id), "t": work.setup.tenant, "task_id": UUID(task["id"])},
        )

    refused = _revert_preview(work, scope)
    assert refused.status_code == 409, refused.text
    assert "UNDO_BLOCKED_BY_DEPENDENCY" in refused.text


def test_external_wait_referenced_by_inbox_reminder_state_blocks_run_revert(work):
    verify_test_target(work.setup.admin)
    overdue_at = (now() - timedelta(days=1)).isoformat()
    scope, [receipt] = _agent_wait_run(
        work, [_wait_args(work, {**create_record(), "next_check_at": overdue_at})]
    )
    wait_id = UUID(receipt["result"]["wait_id"])

    with flow.scoped(work) as session:
        token = session.execute(
            text(
                "SELECT reading_token FROM public.personal_inbox_reminders "
                "WHERE tenant_id=:t AND id=:id AND kind='external_check'"
            ),
            {"t": work.setup.tenant, "id": wait_id},
        ).scalar_one()
    marked = work.setup.client.post(
        "/v1/personal/inbox/states",
        headers=flow.headers(work),
        json={
            "request_key": str(uuid4()),
            "kind": "reminder",
            "target_id": str(wait_id),
            "expected_revision": 0,
            "observed_token": token,
            "mark_read": True,
            "archived": False,
            "followed": False,
        },
    )
    assert marked.status_code == 200, marked.text

    refused = _revert_preview(work, scope)
    assert refused.status_code == 409, refused.text
    assert "UNDO_BLOCKED_BY_DEPENDENCY" in refused.text


def test_external_wait_direct_sql_delete_without_revert_receipt_is_rejected_by_db(work):
    verify_test_target(work.setup.admin)
    _, [receipt] = _agent_wait_run(work, [_wait_args(work, create_record())])
    wait_id = UUID(receipt["result"]["wait_id"])

    with pytest.raises(IntegrityError) as exc:
        with flow.scoped(work) as session:
            cur = session.scalar(
                select(ExternalWaitCurrent).where(
                    ExternalWaitCurrent.tenant_id == work.setup.tenant,
                    ExternalWaitCurrent.wait_id == wait_id,
                )
            )
            assert cur is not None
            session.delete(cur)
    assert "ai.run.revert" in str(exc.value)


def test_a_run_stops_writing_its_own_wait_once_a_person_recorded_on_it(work):
    """P290: a later write would cover the person's and could not be undone with the run."""
    verify_test_target(work.setup.admin)
    scope, [receipt] = _agent_wait_run(work, [_wait_args(work, create_record())])
    wait_id = receipt["result"]["wait_id"]
    record = {
        "action": "commitment",
        "promised_at": (now() + timedelta(days=3)).isoformat(),
        "text": "供方口头回复三天后给图纸",
        "original_timezone": "Asia/Shanghai",
    }

    def refused(revision, value=record):
        arguments = _wait_args(work, value, wait={"id": wait_id, "revision": revision})
        with flow.scoped(work) as session:
            return private_drafts.refuses_direct(session, scope, OPERATION, arguments)

    assert refused(1) is False
    assert refused(1, {"action": "transfer_request"}) is True
    human_record_wait(work, record, wait={"id": wait_id, "revision": 1})
    assert refused(2) is True


@pytest.mark.parametrize(("claim", "commitment"), [(False, True), (True, False), (True, True)])
def test_external_wait_versions_and_mixed_evidence_revert_together(work, claim, commitment):
    setup = work.setup
    scope, receipts = _agent_wait_run(
        work, [_wait_args(work, create_record())], claim=claim, commitment=commitment
    )
    wait_id = UUID(receipts[0]["result"]["wait_id"])
    last_revision = 2 if commitment else 1
    preview = _revert_preview(work, scope)
    assert preview.status_code == 200, preview.text
    done = _revert_execute(work, preview.json()["command"])
    assert done.status_code == 200, done.text
    assert sorted(done.json()["result"]["receipt_ids"]) == sorted(r["id"] for r in receipts)
    assert done.json()["result"]["external_wait_changes"] == [
        {"wait_id": str(wait_id), "removed_revision": last_revision, "status": "withdrawn"}
    ]
    with Session(setup.admin) as admin:
        assert (
            admin.scalar(
                select(ExternalWaitCurrent).where(
                    ExternalWaitCurrent.tenant_id == setup.tenant,
                    ExternalWaitCurrent.wait_id == wait_id,
                )
            )
            is None
        )
        versions = admin.scalars(
            select(ExternalWaitVersion)
            .where(
                ExternalWaitVersion.tenant_id == setup.tenant,
                ExternalWaitVersion.wait_id == wait_id,
            )
            .order_by(ExternalWaitVersion.revision)
        ).all()
        assert [v.revision for v in versions] == list(range(1, last_revision + 1))
        assert admin.get(AgentRun, scope.run_id).revert_receipt_id == UUID(done.json()["id"])
        if claim:
            evidence = admin.get(Claim, UUID(receipts[1]["subject_id"]))
            assert (evidence.status, evidence.revision) == ("reverted", 2)


@pytest.mark.parametrize("first", ["reminder", "undo"])
def test_reminder_and_wait_undo_serialize_both_commit_orders(work, first):
    setup = work.setup
    overdue = {**create_record(), "next_check_at": (now() - timedelta(days=1)).isoformat()}
    scope, [receipt] = _agent_wait_run(work, [_wait_args(work, overdue)])
    wait_id = UUID(receipt["result"]["wait_id"])
    preview = _revert_preview(work, scope)
    assert preview.status_code == 200, preview.text
    undo = Command.model_validate(preview.json()["command"])
    with flow.scoped(work) as s:
        token = s.execute(
            text("SELECT reading_token FROM personal_inbox_reminders WHERE tenant_id=:t AND id=:w"),
            {"t": setup.tenant, "w": wait_id},
        ).scalar_one()
    mark = SaveState(
        kind="reminder",
        target_id=wait_id,
        expected_revision=0,
        observed_token=token,
        mark_read=True,
        archived=False,
        followed=False,
        request_key=uuid4(),
    )
    personal = replace(setup.ctx, category_id=None)

    def transaction(kind):
        return tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.human,
            requester_id=setup.human,
            category_id=setup.category if kind == "undo" else None,
        )

    def apply(s, kind):
        if kind == "undo":
            execute(s, setup.ctx, undo)
        else:
            save_state(s, personal, mark)

    second = "undo" if first == "reminder" else "reminder"
    second_pid, applied, first_committed = Queue(), Event(), Event()

    def competing_write():
        try:
            with transaction(second) as s:
                second_pid.put(s.scalar(text("SELECT pg_backend_pid()")))
                apply(s, second)
                applied.set()
                assert first_committed.wait(60)
        except DomainError as error:
            return error.code
        return "committed"

    waited_on_first = False
    with ThreadPoolExecutor(max_workers=1) as pool:
        try:
            with transaction(first) as s:
                apply(s, first)
                pid = s.scalar(text("SELECT pg_backend_pid()"))
                future = pool.submit(competing_write)
                other = second_pid.get(timeout=60)
                assert pid != other
                deadline = monotonic() + 60
                while not (applied.is_set() or future.done()):
                    blockers = s.scalar(text("SELECT pg_blocking_pids(:pid)"), {"pid": other})
                    if pid in blockers:
                        waited_on_first = True
                        break
                    assert monotonic() < deadline, "No overlap between the two writes"
                    applied.wait(0.02)
        finally:
            first_committed.set()
        outcome = future.result(timeout=60)

    with Session(setup.admin) as s:
        pointer = s.scalar(
            select(ExternalWaitCurrent).where(
                ExternalWaitCurrent.tenant_id == setup.tenant,
                ExternalWaitCurrent.wait_id == wait_id,
            )
        )
        state = s.scalar(
            select(InboxState).where(
                InboxState.tenant_id == setup.tenant, InboxState.target_id == wait_id
            )
        )
        reverted = s.get(AgentRun, scope.run_id).reverted_at is not None
        if first == "reminder":
            assert (outcome, reverted) == ("UNDO_BLOCKED_BY_DEPENDENCY", False)
            assert pointer and state and state.read_through == token
        else:
            assert (outcome, reverted) == ("VERSION_CONFLICT", True)
            assert pointer is None and state is None
    assert waited_on_first, "PostgreSQL did not serialize the competing writes"


def test_incomplete_wait_manifest_rolls_back_both_waits_and_allows_retry(work, monkeypatch):
    from pdos_next.domain.projects.external_wait import revert

    setup = work.setup
    scope, receipts = _agent_wait_run(
        work,
        [_wait_args(work, {**create_record(), "title": title}) for title in ("Drawing", "Price")],
    )
    wait_ids = {UUID(row["result"]["wait_id"]) for row in receipts}
    assert len(wait_ids) == 2
    preview = _revert_preview(work, scope)
    assert preview.status_code == 200, preview.text
    command = preview.json()["command"]
    apply = revert.apply
    with monkeypatch.context() as broken:
        # The domain deletes both pointers, but accidentally omits one from the receipt.
        broken.setattr(revert, "apply", lambda *args: apply(*args)[:1])
        failed = _revert_execute(work, command)
        assert failed.status_code == 422, failed.text
        assert failed.json()["detail"]["reason"] == "CONSTRAINT_VALIDATION_FAILED"
    with Session(setup.admin) as s:
        assert (
            set(
                s.scalars(
                    select(ExternalWaitCurrent.wait_id).where(
                        ExternalWaitCurrent.tenant_id == setup.tenant,
                        ExternalWaitCurrent.wait_id.in_(wait_ids),
                    )
                )
            )
            == wait_ids
        )
        assert s.get(AgentRun, scope.run_id).revert_receipt_id is None
    retried = _revert_execute(work, command)
    assert retried.status_code == 200, retried.text
    assert {
        UUID(row["wait_id"]) for row in retried.json()["result"]["external_wait_changes"]
    } == wait_ids


def test_undo_leaves_the_search_index_for_every_wait_version(work):
    """D982/D997: the undo's own event re-projects each wait version out of the index."""
    from pdos_next.agent.enterprise_search.events import process_event
    from pdos_next.agent.enterprise_search.models import SearchChunk, SearchSource
    from tests.agent.enterprise_search.test_retrieval_pg import event_reference

    setup = work.setup
    scope, receipts = _agent_wait_run(work, [_wait_args(work, create_record())], commitment=True)
    versions = [UUID(receipt["subject_id"]) for receipt in receipts]
    assert len(versions) == 2

    def indexed(version_id):
        with Session(setup.admin) as session:
            source = session.scalar(
                select(SearchSource).where(
                    SearchSource.tenant_id == setup.tenant, SearchSource.source_id == version_id
                )
            )
            chunks = session.scalars(
                select(SearchChunk.id).where(
                    SearchChunk.tenant_id == setup.tenant, SearchChunk.source_id == version_id
                )
            ).all()
            return (source.status if source else None), len(chunks)

    for version_id in versions:
        process_event(setup.engine, event_reference(setup, version_id))
    for version_id in versions:
        status, chunks = indexed(version_id)
        assert status == "ready" and chunks > 0, (version_id, status, chunks)
    preview = _revert_preview(work, scope)
    assert preview.status_code == 200, preview.text
    done = _revert_execute(work, preview.json()["command"])
    assert done.status_code == 200, done.text
    process_event(setup.engine, event_reference(setup, scope.run_id))
    for version_id in versions:
        status, chunks = indexed(version_id)
        assert chunks == 0 and status == "unavailable", (version_id, status, chunks)

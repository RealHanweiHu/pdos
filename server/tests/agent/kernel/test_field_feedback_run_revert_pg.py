# ruff: noqa: F811 -- pytest imports fixtures by name
"""D982 on real PostgreSQL: whole-run undo of ``field.feedback.create``.

A category-level run creates field feedback through the real ``DomainCommands.execute``
path (no prior qualification, ``private_drafts.RULES``); the requester reverts it through
the real ``ai.run.revert`` preview and confirmation.

1. Undo removes the feedback's Current; versions and receipts stay. The field feedback
   page and the single read no longer show it; a second undo and a non-requester's undo
   are refused.
2. A later named location, or another record that references the feedback, blocks undo.
3. An incomplete manifest rolls both pointers back and the undo can be retried.
4. Deleting the Current outside a same-transaction ``ai.run.revert`` fails in the database.
"""

from copy import deepcopy
from dataclasses import replace
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from knowledge.pg.test_publication import (
    configuration,  # noqa: F401 -- explicit fixture dependency
    definition,  # noqa: F401 -- explicit fixture dependency
    knowledge_work,  # noqa: F401 -- explicit fixture dependency
    project,  # noqa: F401 -- explicit fixture dependency
    register,
)
from quality.field_feedback_pg.test_field_chain import command, confirmed, prepare
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.domain_adapter import DomainCommands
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
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Receipt, now
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context, digest
from pdos_next.domain.quality.field_feedback import owner
from pdos_next.domain.quality.field_feedback.models import (
    CREATE,
    FieldFeedbackCurrent,
    FieldFeedbackVersion,
)
from pdos_next.domain.quality.field_feedback.schemas import LOCATE
from pdos_next.errors import DomainError
from tests.agent.kernel.test_execution_binding import ledger

SKILL_KEY = "field_feedback"


def field_work(setup):
    work = SimpleNamespace(setup=setup, at=now())
    return with_source(work)


def with_source(work, *, category_only=True, visibility="private"):
    work.source = register(
        work,
        "Synthetic customer report",
        "Synthetic customer reports vibration; batch and configuration unknown.",
        category_only=category_only,
        visibility=visibility,
    )
    return work


def feedback_args(work, title="Synthetic customer vibration", *, visibility="private"):
    return {
        "visibility": visibility,
        "title": title,
        "description": "Customer reported vibration; investigate the actual identity.",
        "channel": "customer",
        "feedback_kind": "opinion",
        "received_at": work.at.isoformat(),
        "reported": {
            "product_label": "Unverified model label",
            "batch_label": None,
            "configuration_label": None,
        },
        "purpose": "Keep the unknown identity unknown until a named location.",
        "sources": [deepcopy(work.source)],
        "reason": "按原件登记现场反馈",
    }


def agent_run(work, calls, *, requester=None, product=None):
    """Execute ``field.feedback.create`` calls in one real T0 run (category-level by default)."""
    setup = work.setup
    requester = requester or setup.human
    f = ledger()
    f.scope = replace(
        f.scope,
        tenant_id=setup.tenant,
        category_id=setup.category,
        requester_id=requester,
        writer_id=setup.agent,
        product_id=product,
        project_id=None,
        proposal_id=None,
        trigger="conversation",
    )
    skill = f.catalog._skills[SKILL_KEY]
    bound = SkillBinding(
        key=skill.key, version=skill.version, digest=skill.digest, load_event_id=uuid4()
    )
    visible = skill.visible_operations()
    binding = ModelBinding(
        model_version=f.route.version,
        model_route_digest=f.route.digest,
        tool_definitions_digest=disclosure_digest(f.registry, "main", visible, f.scope),
        prompt_digest=digest("prefix"),
        isolation="main",
        cancel_epoch=0,
        loaded_skills=(bound,),
    )
    for name in ("tenant_id", "category_id", "requester_id", "writer_id", "product_id"):
        setattr(f.run, name, getattr(f.scope, name))
    f.run.project_id = f.run.proposal_id = None
    f.run.trigger, f.run.goal = "conversation", "Synthetic field feedback revert test"
    f.run.intent_key, f.run.intent_digest = str(uuid4()), digest(str(uuid4()))
    f.run.read_sources = [
        {"artifact_id": str(work.source["id"]), "expected_revision": 1}
        | ({"product_id": str(product)} if product else {})
    ]
    f.run.versions = {
        "model_version": f.route.version,
        "model_route_digest": f.route.digest,
        "tool_definitions": {"main": binding.tool_definitions_digest},
        "prompt_prefixes": {"main": binding.prompt_digest},
    }
    with tenant_session(
        setup.admin,
        setup.tenant,
        actor_id=requester,
        requester_id=requester,
        category_id=setup.category,
    ) as session:
        session.expire_on_commit = False
        if (
            session.scalar(
                select(TenantSkillEnablement).where(
                    TenantSkillEnablement.tenant_id == setup.tenant,
                    TenantSkillEnablement.skill_key == SKILL_KEY,
                )
            )
            is None
        ):
            session.add(
                TenantSkillEnablement(tenant_id=setup.tenant, skill_key=SKILL_KEY, enabled=True)
            )
        session.add(
            AgentSession(
                id=f.scope.session_id,
                tenant_id=setup.tenant,
                category_id=setup.category,
                product_id=product,
                project_id=None,
                owner_id=requester,
            )
        )
        session.flush()
        session.add(f.run)
        session.flush()
        session.add(
            AgentEvent(
                id=bound.load_event_id,
                tenant_id=setup.tenant,
                run_id=f.scope.run_id,
                sequence=1,
                body={
                    "type": "skill_loaded",
                    "key": bound.key,
                    "version": bound.version,
                    "digest": bound.digest,
                    "isolation": "main",
                },
            )
        )
    adapter = DomainCommands(
        setup.engine, catalog=f.catalog, registry=f.registry, route=lambda *_: f.route
    )
    receipts = []
    for arguments in calls:
        model_id = uuid4()
        with tenant_session(
            setup.admin,
            setup.tenant,
            actor_id=requester,
            requester_id=requester,
            category_id=setup.category,
        ) as session:
            session.add(
                AgentToolCall(
                    id=model_id,
                    tenant_id=setup.tenant,
                    run_id=f.scope.run_id,
                    call_key=str(uuid4()),
                    tool="model",
                    state="completed",
                    input_digest=digest(f"field feedback call {model_id}"),
                    execution_binding=binding.model_dump(mode="json"),
                    result={"calls": [{"id": "c0", "name": CREATE, "arguments": arguments}]},
                )
            )
        receipts.append(
            adapter.execute(
                f.scope,
                CREATE,
                deepcopy(arguments),
                execution_key(f.scope.run_id, model_id, 0),
                source=WriteSource(skill=bound, model_call_id=model_id, response_index=0),
            )
        )
    store = KernelStore(setup.engine)
    with store.transaction(f.scope, lock=True) as (_, row):
        row.state, row.result = "completed", {"synthetic_history": True}
    return f.scope, receipts


def pointer(setup, feedback_id):
    with Session(setup.admin) as session:
        return session.scalar(
            select(FieldFeedbackCurrent).where(
                FieldFeedbackCurrent.tenant_id == setup.tenant,
                FieldFeedbackCurrent.feedback_id == UUID(str(feedback_id)),
            )
        )


def test_a_run_creates_field_feedback(setup):
    verify_test_target(setup.admin)
    work = field_work(setup)
    _, [receipt] = agent_run(work, [feedback_args(work)])
    assert receipt["operation"] == CREATE
    with Session(setup.admin) as session:
        row = session.get(FieldFeedbackVersion, UUID(receipt["subject_id"]))
        assert row.actor_id == setup.agent and row.requester_id == setup.human
        assert row.product_id is None and row.revision == 1
    assert pointer(setup, row.feedback_id) is not None


def preview(setup, scope, actor=None):
    headers = (
        {"Authorization": f"Bearer {setup.tokens[actor]}"} if actor is not None else setup.headers
    )
    return setup.client.post(
        f"/v1/categories/{setup.category}/agent-runs/{scope.run_id}/revert-preview",
        headers=headers,
    )


def confirm(setup, value):
    return setup.client.post(
        f"/v1/categories/{setup.category}/commands", headers=setup.headers, json=value
    )


def listed_ids(setup):
    response = setup.client.get(
        f"/v1/categories/{setup.category}/field-feedback", headers=setup.headers
    )
    assert response.status_code == 200, response.text
    return {row["id"] for row in response.json()["feedbacks"]}


def refused(setup, scope):
    response = preview(setup, scope)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "UNDO_BLOCKED_BY_DEPENDENCY"
    with Session(setup.admin) as session:
        assert session.get(AgentRun, scope.run_id).reverted_at is None


def test_undo_removes_the_feedback_from_every_reader(setup):
    work = field_work(setup)
    scope, [receipt] = agent_run(work, [feedback_args(work)])
    feedback_id = receipt["subject_id"]  # revision 1: the version id is the feedback id
    assert feedback_id in listed_ids(setup)
    assert preview(setup, scope, actor=setup.peer).status_code == 403

    ready = preview(setup, scope)
    assert ready.status_code == 200, ready.text
    done = confirm(setup, ready.json()["command"])
    assert done.status_code == 200, done.text
    assert done.json()["result"]["field_feedback_changes"] == [
        {"feedback_id": feedback_id, "removed_revision": 1, "status": "withdrawn"}
    ]
    assert pointer(setup, feedback_id) is None
    with Session(setup.admin) as session:
        assert session.get(FieldFeedbackVersion, UUID(feedback_id)) is not None
        assert session.get(Receipt, UUID(receipt["id"])) is not None
        assert session.get(AgentRun, scope.run_id).revert_receipt_id == UUID(done.json()["id"])
    assert feedback_id not in listed_ids(setup)
    ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    with (
        pytest.raises(DomainError),
        tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.human,
            requester_id=setup.human,
            category_id=setup.category,
        ) as session,
    ):
        owner.current(session, ctx, UUID(feedback_id))
    assert preview(setup, scope).status_code == 409


def test_a_later_named_location_blocks_undo(knowledge_work):
    work = with_source(knowledge_work)
    setup = work.setup
    scope, [receipt] = agent_run(work, [feedback_args(work)])
    feedback_id = receipt["subject_id"]
    locate, _ = prepare(
        work,
        command(
            work,
            LOCATE,
            {
                "feedback": {"id": feedback_id, "revision": 1},
                "project_id": str(work.project_id),
                "engineering_configuration": {
                    "id": work.config["engineering"]["subject_id"],
                    "revision": 1,
                },
                "manufacturing_configuration": {
                    "id": work.config["process"]["subject_id"],
                    "revision": 1,
                },
                "batch": None,
                "sources": [work.source],
                "reason": "Confirm the actual fixed configuration and project.",
            },
        ),
    )
    confirmed(work, locate)
    refused(setup, scope)
    assert pointer(setup, feedback_id).revision == 2


def test_another_record_that_references_the_feedback_blocks_undo(knowledge_work):
    work = with_source(knowledge_work)
    setup = work.setup
    scope, [receipt] = agent_run(work, [feedback_args(work)])
    feedback_id = receipt["subject_id"]
    project_id = work.project_id
    with Session(setup.admin) as session:
        session.execute(text("SET LOCAL session_replication_role = replica"))
        session.execute(
            text(
                "INSERT INTO notifications (id,tenant_id,category_id,project_id,recipient_id,"
                "category,reason,subject_kind,subject_id,merge_key,actor_ids,event_count,"
                "first_at,last_at,latest,delivery,change_seq,created_at) VALUES "
                "(:id,:t,:c,:p,:r,'follow','field_check','project',:p,:k,ARRAY[]::uuid[],1,"
                "now(),now(),CAST(:b AS jsonb),'instant',1,now())"
            ),
            {
                "id": uuid4(),
                "t": setup.tenant,
                "c": setup.category,
                "p": project_id,
                "r": setup.human,
                "k": f"field:{feedback_id}",
                "b": f'{{"feedback_id": "{feedback_id}"}}',
            },
        )
        session.commit()
    refused(setup, scope)
    assert pointer(setup, feedback_id) is not None


def test_an_incomplete_manifest_rolls_back_both_pointers_and_allows_retry(setup, monkeypatch):
    from pdos_next.domain.quality.field_feedback import revert

    work = field_work(setup)
    scope, receipts = agent_run(
        work, [feedback_args(work, title) for title in ("Vibration", "Noise")]
    )
    ids = sorted(row["subject_id"] for row in receipts)
    ready = preview(setup, scope)
    assert ready.status_code == 200, ready.text
    apply = revert.apply
    with monkeypatch.context() as broken:
        broken.setattr(revert, "apply", lambda *args: apply(*args)[:1])
        failed = confirm(setup, ready.json()["command"])
        assert failed.status_code == 422, failed.text
        assert failed.json()["detail"]["reason"] == "CONSTRAINT_VALIDATION_FAILED"
    assert all(pointer(setup, value) is not None for value in ids)
    retried = confirm(setup, ready.json()["command"])
    assert retried.status_code == 200, retried.text
    changes = retried.json()["result"]["field_feedback_changes"]
    assert [row["feedback_id"] for row in changes] == ids
    assert all(pointer(setup, value) is None for value in ids)


def test_direct_delete_without_a_run_undo_fails_in_the_database(setup):
    work = field_work(setup)
    _, [receipt] = agent_run(work, [feedback_args(work)])
    with (
        pytest.raises(IntegrityError) as failure,
        tenant_session(
            setup.engine,
            setup.tenant,
            actor_id=setup.human,
            requester_id=setup.human,
            category_id=setup.category,
        ) as session,
    ):
        session.delete(
            session.scalar(
                select(FieldFeedbackCurrent).where(
                    FieldFeedbackCurrent.tenant_id == setup.tenant,
                    FieldFeedbackCurrent.feedback_id == UUID(receipt["subject_id"]),
                )
            )
        )
    assert "ai.run.revert" in str(failure.value)
    assert pointer(setup, receipt["subject_id"]) is not None


def test_a_product_level_run_reverts_and_leaves_the_search_index(setup):
    from pdos_next.agent.enterprise_search.events import process_event
    from pdos_next.agent.enterprise_search.models import SearchChunk, SearchSource
    from tests.agent.enterprise_search.test_retrieval_pg import event_reference

    work = with_source(SimpleNamespace(setup=setup, at=now()), category_only=False)
    scope, [receipt] = agent_run(work, [feedback_args(work)], product=setup.product)
    version_id = UUID(receipt["subject_id"])
    with Session(setup.admin) as session:
        assert session.get(FieldFeedbackVersion, version_id).product_id == setup.product

    def indexed():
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

    process_event(setup.engine, event_reference(setup, version_id))
    status, chunks = indexed()
    assert status == "ready" and chunks > 0
    done = confirm(setup, preview(setup, scope).json()["command"])
    assert done.status_code == 200, done.text
    assert pointer(setup, version_id) is None
    # The undo's own event re-projects the withdrawn version out of the derived index.
    process_event(setup.engine, event_reference(setup, scope.run_id))
    status, chunks = indexed()
    assert status == "unavailable" and chunks == 0


def test_a_peers_private_action_blocks_undo_though_the_requester_cannot_see_it(setup):
    work = with_source(
        SimpleNamespace(setup=setup, at=now()), category_only=False, visibility="category"
    )
    scope, [receipt] = agent_run(
        work, [feedback_args(work, visibility="category")], product=setup.product
    )
    feedback_id = receipt["subject_id"]
    peer = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    peer_source = register(
        SimpleNamespace(
            setup=SimpleNamespace(**{**vars(setup), "headers": peer, "human": setup.peer})
        ),
        "Peer containment original",
        "Peer isolated the reported units.",
    )
    action, _ = prepare(
        work,
        command(
            work,
            "field.feedback.action.record",
            {
                "feedback": {"id": feedback_id, "revision": 1},
                "action_kind": "containment",
                "description": "Peer recorded a private containment.",
                "occurred_at": work.at.isoformat(),
                "visibility": "private",
                "sources": [peer_source],
                "reason": "Record an actual containment fact.",
            },
        ),
        headers=peer,
    )
    ready = setup.client.post(
        f"/v1/categories/{setup.category}/commands/preview", headers=peer, json=action
    )
    assert ready.status_code == 200, ready.text
    recorded = setup.client.post(
        f"/v1/categories/{setup.category}/commands", headers=peer, json=ready.json()["command"]
    )
    assert recorded.status_code == 200, recorded.text
    # The requester cannot read the peer's private response; the database guard still finds it.
    refused(setup, scope)
    assert pointer(setup, feedback_id) is not None


def test_an_undo_cannot_take_a_persons_feedback_along(setup, monkeypatch):
    from pdos_next.domain.quality.field_feedback import revert

    work = field_work(setup)
    human, _ = prepare(
        work, command(work, CREATE, feedback_args(work, "Human"), category_only=True)
    )
    made = confirm(setup, human)
    assert made.status_code == 200, made.text
    human_id = made.json()["subject_id"]
    scope, _ = agent_run(work, [feedback_args(work, "AI")])
    ready = preview(setup, scope)
    assert ready.status_code == 200, ready.text
    apply = revert.apply

    def greedy(s, ctx, plan):
        changes = apply(s, ctx, plan)
        s.delete(
            s.scalar(
                select(FieldFeedbackCurrent).where(
                    FieldFeedbackCurrent.tenant_id == setup.tenant,
                    FieldFeedbackCurrent.feedback_id == UUID(human_id),
                )
            )
        )
        s.flush()
        return changes

    with monkeypatch.context() as broken:
        broken.setattr(revert, "apply", greedy)
        failed = confirm(setup, ready.json()["command"])
        assert failed.status_code == 422, failed.text
    assert pointer(setup, human_id) is not None
    with Session(setup.admin) as session:
        assert session.get(AgentRun, scope.run_id).revert_receipt_id is None

# ruff: noqa: F811 -- pytest imports fixtures by name
"""D982 on real PostgreSQL: whole-run undo of ``supply.commitment.record``.

A run writes supplier commitments through the real ``DomainCommands.execute`` path (no
prior qualification, ``private_drafts.RULES``). The requester reverts it through the real
``ai.run.revert`` preview and confirmation.

1. Undo removes the commitment's Current. Versions and receipts stay as history. The
   build's commitments page, the single read, recovery options and 小Pai
   ``supply.commitment.read`` no longer show it. A second undo is refused.
2. A run that created and then revised the same commitment reverts cleanly.
3. A later human revision, or a run that only revised a human commitment, blocks undo.
4. Another record that references the commitment blocks undo.
5. Deleting the Current outside a same-transaction ``ai.run.revert`` fails in the database.
6. One run that created, revised and closed reverts whole; an incomplete manifest rolls
   both pointers back; a second run's revision blocks the first run's undo.
7. D995: a run may create a commitment only for its fixed demand and only on a Build its
   requester can read; configuration reads admit a stored live run and nothing else.
8. D974 (P283): a named kit confirmation that cites the run's commitment blocks undo, and
   the commitment and the confirmation both stay.
"""

from copy import deepcopy
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from builds.test_build_demand import demand_work  # noqa: F401 - imported fixture
from builds.test_builds import (  # noqa: F401 - fixture dependencies
    build_command,
    configuration,
    definition,
    project,
)
from manufacturing.test_supply_commitments import (  # noqa: F401 - imported fixture
    command,
    commitment_work,
    create,
    ref,
    scoped,
    sent,
    source_ref,
    view,
)
from manufacturing.test_supply_execution import supply_work  # noqa: F401 - imported fixture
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
from pdos_next.core.models import Receipt
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context, digest
from pdos_next.domain.builds.models import Build
from pdos_next.domain.manufacturing.supply_commitments.models import (
    SupplyCommitmentCurrent,
    SupplyCommitmentVersion,
)
from pdos_next.domain.manufacturing.supply_commitments.schemas import OPERATION
from pdos_next.domain.manufacturing.supply_commitments.service import (
    build_view,
    get_commitment,
)
from pdos_next.domain.manufacturing.supply_execution.service import _build_commitments
from pdos_next.errors import DomainError
from tests.agent.kernel.test_execution_binding import ledger

SKILL_KEY, GROUP = "build_execution", "supply_cost"

REVISE = {
    "action": "revise",
    "quantity": "20",
    "unit": "ea",
    "promised_at": "2026-11-25T09:00:00+08:00",
    "original_timezone": "Asia/Shanghai",
    "text": "供方改期到 11 月 25 日，先交 20 台",
}


def ai_create(work):
    return create(work, statement=None, sources=[source_ref(work)])


def ai_revise(work, commitment):
    return {"commitment": commitment, "sources": [source_ref(work)], "record": deepcopy(REVISE)}


def _project_id(setup, work):
    with Session(setup.admin) as session:
        return session.get(Build, UUID(work["build_id"])).project_id


def agent_run(setup, work, calls, *, requester=None):
    """Execute ``supply.commitment.record`` calls in one real exempt T0 run.

    Each entry is a payload, or a callable taking the receipts so far, so one run can
    revise the commitment it just created.
    """
    requester = requester or setup.human
    f = ledger()
    f.scope = replace(
        f.scope,
        tenant_id=setup.tenant,
        category_id=setup.category,
        requester_id=requester,
        writer_id=setup.agent,
        product_id=setup.product,
        project_id=_project_id(setup, work),
        trigger="conversation",
    )
    skill = f.catalog._skills[SKILL_KEY]
    bound = SkillBinding(
        key=skill.key,
        version=skill.version,
        digest=skill.digest,
        load_event_id=uuid4(),
        tool_groups=(GROUP,),
    )
    visible = skill.visible_operations((GROUP,))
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
    f.run.project_id = f.scope.project_id
    f.run.trigger, f.run.goal = "conversation", "Synthetic supply commitment revert test"
    f.run.intent_key, f.run.intent_digest = str(uuid4()), digest(str(uuid4()))
    f.run.read_sources = [
        {
            "artifact_id": str(work["commitment_source"]),
            "expected_revision": 1,
            "product_id": str(setup.product),
        }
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
        actor_id=setup.human,
        requester_id=setup.human,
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
                product_id=setup.product,
                project_id=f.scope.project_id,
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
    for call in calls:
        arguments = call(receipts) if callable(call) else call
        model_id = uuid4()
        with tenant_session(
            setup.admin,
            setup.tenant,
            actor_id=setup.human,
            requester_id=setup.human,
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
                    input_digest=digest(f"supply commitment call {model_id}"),
                    execution_binding=binding.model_dump(mode="json"),
                    result={"calls": [{"id": "c0", "name": OPERATION, "arguments": arguments}]},
                )
            )
        receipts.append(
            adapter.execute(
                f.scope,
                OPERATION,
                deepcopy(arguments),
                execution_key(f.scope.run_id, model_id, 0),
                source=WriteSource(skill=bound, model_call_id=model_id, response_index=0),
            )
        )
    store = KernelStore(setup.engine)
    with store.transaction(f.scope, lock=True) as (_, row):
        row.state, row.result = "completed", {"synthetic_history": True}
    return f.scope, receipts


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


def pointer(setup, commitment_id):
    with Session(setup.admin) as session:
        return session.scalar(
            select(SupplyCommitmentCurrent).where(
                SupplyCommitmentCurrent.tenant_id == setup.tenant,
                SupplyCommitmentCurrent.commitment_id == UUID(str(commitment_id)),
            )
        )


def versions(setup, commitment_id):
    with Session(setup.admin) as session:
        return session.scalars(
            select(SupplyCommitmentVersion)
            .where(
                SupplyCommitmentVersion.tenant_id == setup.tenant,
                SupplyCommitmentVersion.commitment_id == UUID(str(commitment_id)),
            )
            .order_by(SupplyCommitmentVersion.revision)
        ).all()


def refused(setup, scope):
    response = preview(setup, scope)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "UNDO_BLOCKED_BY_DEPENDENCY"
    with Session(setup.admin) as session:
        assert session.get(AgentRun, scope.run_id).reverted_at is None


def xiaopai_read(setup, work):
    # ``supply.commitment.read`` returns this build view (``project_work_reads``).
    with scoped(setup) as session:
        return build_view(session, human_ctx(setup), setup.product, UUID(work["build_id"]))


def human_ctx(setup):
    return Context(setup.tenant, setup.human, setup.human, category_id=setup.category)


def attention_keys(setup):
    response = setup.client.get(
        "/v1/personal/attention", params={"queue": "external"}, headers=setup.headers
    )
    assert response.status_code == 200, response.text
    return {item["id"] for item in response.json()["items"]}


def test_undo_removes_the_commitment_from_every_reader(setup, commitment_work):
    verify_test_target(setup.admin)
    work = commitment_work
    scope, [receipt] = agent_run(setup, work, [ai_create(work)])
    commitment_id = receipt["result"]["commitment_id"]
    assert view(setup, work)["commitments"][0]["ai_written"] is True
    lines = view(setup, work)["lines"]
    motor = next(line for line in lines if line["material_id"] == work["motor"])
    assert motor["commitments"] == [commitment_id]
    # The promise date has passed, so the follow-up prompt is live for the requester.
    assert f"supply_commitment_check:{commitment_id}" in attention_keys(setup)
    # Only the requester can undo their run.
    assert preview(setup, scope, actor=setup.peer).status_code == 403

    done = confirm(setup, (ready := preview(setup, scope)).json()["command"])
    assert ready.status_code == 200, ready.text
    assert done.status_code == 200, done.text
    assert done.json()["result"]["supply_commitment_changes"] == [
        {"commitment_id": commitment_id, "removed_revision": 1, "status": "withdrawn"}
    ]
    assert pointer(setup, commitment_id) is None
    assert [v.revision for v in versions(setup, commitment_id)] == [1]
    with Session(setup.admin) as session:
        assert session.get(Receipt, UUID(receipt["id"])) is not None
        assert session.get(AgentRun, scope.run_id).revert_receipt_id == UUID(done.json()["id"])

    listed = view(setup, work)
    assert listed["commitments"] == []
    motor = next(line for line in listed["lines"] if line["material_id"] == work["motor"])
    assert motor["commitments"] == [] and motor["open_commitments"] == 0
    assert xiaopai_read(setup, work)["commitments"] == []
    assert f"supply_commitment_check:{commitment_id}" not in attention_keys(setup)
    ctx = human_ctx(setup)
    with pytest.raises(DomainError) as missing, scoped(setup) as session:
        get_commitment(session, ctx, setup.product, commitment_id)
    assert missing.value.code == "FORBIDDEN_SCOPE"
    with scoped(setup) as session:
        assert _build_commitments(session, ctx, setup.product, UUID(work["build_id"])) == []

    again = preview(setup, scope)
    assert again.status_code == 409, again.text


def test_a_run_that_created_and_revised_its_commitment_reverts_both(setup, commitment_work):
    work = commitment_work
    scope, receipts = agent_run(
        setup, work, [ai_create(work), lambda done: ai_revise(work, ref(done[0]))]
    )
    commitment_id = receipts[0]["result"]["commitment_id"]
    assert receipts[1]["subject_revision"] == 2
    done = confirm(setup, preview(setup, scope).json()["command"])
    assert done.status_code == 200, done.text
    assert done.json()["result"]["supply_commitment_changes"] == [
        {"commitment_id": commitment_id, "removed_revision": 2, "status": "withdrawn"}
    ]
    assert pointer(setup, commitment_id) is None
    assert [v.revision for v in versions(setup, commitment_id)] == [1, 2]
    assert view(setup, work)["commitments"] == []


def test_a_later_human_revision_blocks_undo(setup, commitment_work):
    work = commitment_work
    scope, [receipt] = agent_run(setup, work, [ai_create(work)])
    sent(
        setup,
        command(setup, {"commitment": ref(receipt), "statement": "供方来电改期", "record": REVISE}),
    )
    refused(setup, scope)
    assert pointer(setup, receipt["result"]["commitment_id"]).revision == 2


def test_a_run_that_only_revised_a_human_commitment_is_refused(setup, commitment_work):
    work = commitment_work
    human = sent(setup, command(setup, create(work)))
    scope, _ = agent_run(setup, work, [ai_revise(work, ref(human))])
    refused(setup, scope)
    assert pointer(setup, human["result"]["commitment_id"]).revision == 2


def test_another_record_that_references_the_commitment_blocks_undo(setup, commitment_work):
    work = commitment_work
    scope, [receipt] = agent_run(setup, work, [ai_create(work)])
    commitment_id = receipt["result"]["commitment_id"]
    # A notification that names the commitment is a later consumer of it.
    project_id = _project_id(setup, work)
    with Session(setup.admin) as session:
        session.execute(text("SET LOCAL session_replication_role = replica"))
        session.execute(
            text(
                "INSERT INTO notifications (id,tenant_id,category_id,project_id,recipient_id,"
                "category,reason,subject_kind,subject_id,merge_key,actor_ids,event_count,"
                "first_at,last_at,latest,delivery,change_seq,created_at) VALUES "
                "(:id,:t,:c,:p,:r,'follow','supply_check','project',:p,:k,ARRAY[]::uuid[],1,"
                "now(),now(),CAST(:b AS jsonb),'instant',1,now())"
            ),
            {
                "id": uuid4(),
                "t": setup.tenant,
                "c": setup.category,
                "p": project_id,
                "r": setup.human,
                "k": f"supply:{commitment_id}",
                "b": f'{{"commitment_id": "{commitment_id}"}}',
            },
        )
        session.commit()
    refused(setup, scope)
    assert pointer(setup, commitment_id) is not None


def test_a_kit_confirmation_citing_the_commitment_blocks_undo(setup, commitment_work):
    from builds.kit_support import confirm_kit

    from pdos_next.domain.builds.models import BuildKitConfirmation

    work = commitment_work
    scope, [receipt] = agent_run(setup, work, [ai_create(work)])
    commitment_id = receipt["result"]["commitment_id"]
    current = pointer(setup, commitment_id)
    kit, _ = confirm_kit(
        setup,
        work["build_id"],
        commitments=[{"commitment_id": commitment_id, "revision": current.revision}],
    )
    refused(setup, scope)
    assert pointer(setup, commitment_id) is not None
    with Session(setup.admin) as session:
        row = session.get(BuildKitConfirmation, UUID(kit["subject_id"]))
        assert row.commitments == [{"commitment_id": commitment_id, "revision": current.revision}]
    # A confirmation that cites nothing leaves the commitment to the run's undo.
    other_supplier = create(
        work,
        statement=None,
        sources=[source_ref(work)],
        record={"supplier_ref": "ACME-02", "text": "另一家供方说 11 月 22 日前交 30 台电机"},
    )
    other, [second] = agent_run(setup, work, [other_supplier])
    assert second["result"]["commitment_id"] != commitment_id
    confirm_kit(setup, work["build_id"])
    done = confirm(setup, preview(setup, other).json()["command"])
    assert done.status_code == 200, done.text
    assert pointer(setup, second["result"]["commitment_id"]) is None


def test_direct_delete_without_a_run_undo_fails_in_the_database(setup, commitment_work):
    work = commitment_work
    _, [receipt] = agent_run(setup, work, [ai_create(work)])
    with pytest.raises(IntegrityError) as failure, scoped(setup) as session:
        current = session.scalar(
            select(SupplyCommitmentCurrent).where(
                SupplyCommitmentCurrent.tenant_id == setup.tenant,
                SupplyCommitmentCurrent.commitment_id == UUID(receipt["result"]["commitment_id"]),
            )
        )
        session.delete(current)
    assert "ai.run.revert" in str(failure.value)
    assert pointer(setup, receipt["result"]["commitment_id"]) is not None


def test_one_run_that_created_revised_and_closed_reverts_whole(setup, commitment_work):
    work = commitment_work
    close = {"action": "close", "result": "供方来函：已发货，余量另行跟进"}
    scope, receipts = agent_run(
        setup,
        work,
        [
            ai_create(work),
            lambda done: ai_revise(work, ref(done[0])),
            lambda done: {
                "commitment": ref(done[1]),
                "sources": [source_ref(work)],
                "record": close,
            },
        ],
    )
    commitment_id = receipts[0]["result"]["commitment_id"]
    assert receipts[2]["result"]["state"] == "closed"
    done = confirm(setup, preview(setup, scope).json()["command"])
    assert done.status_code == 200, done.text
    assert done.json()["result"]["supply_commitment_changes"] == [
        {"commitment_id": commitment_id, "removed_revision": 3, "status": "withdrawn"}
    ]
    assert pointer(setup, commitment_id) is None
    assert [v.revision for v in versions(setup, commitment_id)] == [1, 2, 3]


def test_an_incomplete_manifest_rolls_back_both_pointers_and_allows_retry(
    setup, commitment_work, monkeypatch
):
    from pdos_next.domain.manufacturing.supply_commitments import revert

    work = commitment_work
    scope, receipts = agent_run(
        setup,
        work,
        [
            create(
                work,
                statement=None,
                sources=[source_ref(work)],
                record={"supplier_ref": supplier_ref},
            )
            for supplier_ref in ("ACME-01", "ACME-02")
        ],
    )
    ids = sorted(row["result"]["commitment_id"] for row in receipts)
    assert len(set(ids)) == 2
    ready = preview(setup, scope)
    assert ready.status_code == 200, ready.text
    apply = revert.apply
    with monkeypatch.context() as broken:
        # The domain deletes both pointers but leaves one out of the receipt: the
        # pointer guard (it must be listed) and the run atom (manifest) both refuse.
        broken.setattr(revert, "apply", lambda *args: apply(*args)[:1])
        failed = confirm(setup, ready.json()["command"])
        assert failed.status_code == 422, failed.text
        assert failed.json()["detail"]["reason"] == "CONSTRAINT_VALIDATION_FAILED"
    assert all(pointer(setup, value) is not None for value in ids)
    with Session(setup.admin) as session:
        assert session.get(AgentRun, scope.run_id).revert_receipt_id is None
    retried = confirm(setup, ready.json()["command"])
    assert retried.status_code == 200, retried.text
    changes = retried.json()["result"]["supply_commitment_changes"]
    assert [row["commitment_id"] for row in changes] == ids
    assert all(pointer(setup, value) is None for value in ids)


def test_a_run_cannot_commit_a_material_outside_the_fixed_demand(setup, commitment_work):
    work = commitment_work
    stray = create(
        work,
        statement=None,
        sources=[source_ref(work)],
        record={"material_id": str(uuid4())},
    )
    with pytest.raises(DomainError) as refused_write:
        agent_run(setup, work, [stray])
    assert refused_write.value.code == "FORBIDDEN_SCOPE"


def test_a_second_run_revising_the_commitment_blocks_the_first_runs_undo(setup, commitment_work):
    work = commitment_work
    first, [receipt] = agent_run(setup, work, [ai_create(work)])
    second, _ = agent_run(setup, work, [ai_revise(work, ref(receipt))])
    # Same writer and requester, but another run's receipt: the first run's result
    # was continued, so it can no longer be withdrawn whole.
    refused(setup, first)
    assert pointer(setup, receipt["result"]["commitment_id"]).revision == 2
    # The second run only revised a commitment it did not create: not undoable either.
    refused(setup, second)


def test_a_run_cannot_reach_a_build_its_requester_cannot_read(setup, commitment_work):
    work = commitment_work
    # The Build and its source are the human's private records; the peer's run fails.
    with pytest.raises(DomainError) as refused_write:
        agent_run(setup, work, [ai_create(work)], requester=setup.peer)
    assert refused_write.value.status == 403


def test_configuration_reads_admit_only_a_stored_live_run(setup, commitment_work):
    from pdos_next.domain.builds.configurations.service import (
        get_bom,
        get_engineering,
        get_process,
        list_configurations,
    )

    work = commitment_work
    finished, _ = agent_run(setup, work, [ai_create(work)])
    with Session(setup.admin) as session:
        from pdos_next.domain.builds.configurations.models import EngineeringConfiguration

        build = session.get(Build, UUID(work["build_id"]))
        records = {
            get_engineering: build.engineering_configuration_id,
            get_bom: session.get(
                EngineeringConfiguration, build.engineering_configuration_id
            ).bom_id,
            get_process: build.manufacturing_configuration_id,
        }
    contexts = {
        "legacy S0 run": Context(
            setup.tenant, setup.agent, setup.human, category_id=setup.category, run_id=uuid4()
        ),
        "unknown run": Context(
            setup.tenant,
            setup.agent,
            setup.human,
            category_id=setup.category,
            agent_run_id=uuid4(),
            agent_call_id=uuid4(),
            cancel_epoch=0,
        ),
        "finished run": Context(
            setup.tenant,
            setup.agent,
            setup.human,
            category_id=setup.category,
            agent_run_id=finished.run_id,
            agent_call_id=uuid4(),
            cancel_epoch=0,
        ),
    }
    for name, ctx in contexts.items():
        for read, identity in records.items():
            with (
                pytest.raises(DomainError) as refused_read,
                tenant_session(
                    setup.engine,
                    setup.tenant,
                    actor_id=setup.agent,
                    requester_id=setup.human,
                    category_id=setup.category,
                ) as session,
            ):
                read(session, ctx, setup.product, identity)
            # Refused by the gate (403) or by the stored run's own state (a finished
            # run cannot start a new call, 409); never read.
            assert refused_read.value.status in {403, 409}, (name, read.__name__)
        # Listing stays for a named human only.
        with (
            pytest.raises(DomainError) as refused_list,
            tenant_session(
                setup.engine,
                setup.tenant,
                actor_id=setup.agent,
                requester_id=setup.human,
                category_id=setup.category,
            ) as session,
        ):
            list_configurations(session, ctx, setup.product)
        assert refused_list.value.code == "NAMED_DECISION_REQUIRED", name

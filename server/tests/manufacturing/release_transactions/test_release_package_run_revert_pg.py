# ruff: noqa: F811 -- pytest imports fixtures by name
"""D982 on real PostgreSQL: whole-run undo of ``release.package.assemble``.

小Pai assembles a release package through the real ``DomainCommands.execute`` path (no prior
qualification, ``private_drafts.RULES``), with the run bound to exactly the originals the
assembly requires; the requester reverts it through the real ``ai.run.revert`` preview and
confirmation.

1. Undo removes the series' Current; versions and the receipt stay. The package list skips
   the series and a direct read refuses it; a second undo and a non-requester are refused.
2. A person re-assembling the series after the run, or a run that only re-assembled a
   person's series, blocks the undo.
3. One run that assembled two versions of its own series reverts whole.
4. A named retire disposition on the package blocks the undo.
5. An undo cannot take a person's package along in the same transaction.
6. A reader who may see v1 but not v2 still reads and lists v1 as a live series' history
   (the series is live although its pointer row is hidden from them).
"""

from copy import deepcopy
from dataclasses import replace
from uuid import UUID, uuid4

import pytest
from projects.test_project_first_plan import post
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from manufacturing.native_pilot_transactions import fixtures as upstream
from manufacturing.release_transactions.test_transactions import prepare, root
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
from pdos_next.core.service import digest
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration
from pdos_next.domain.manufacturing.release.constants import ASSEMBLE
from pdos_next.domain.manufacturing.release.models import ReleasePackage, ReleasePackageCurrent
from pdos_next.domain.quality.execution.models import QualityIssueCurrent
from tests.agent.kernel.test_execution_binding import ledger

SKILL_KEY = "release_handover"


def assemble_payload(work):
    """The same real package declaration the human release loop assembles."""
    create, _ = upstream.prepare(
        work, upstream.CREATE_OPERATION, work.create.model_dump(mode="json")
    )
    saved_pilot = upstream.post(work.setup, create)
    assert saved_pilot.status_code == 200, saved_pilot.text
    with upstream.publication.session(work) as s:
        engineering = s.get(EngineeringConfiguration, work.basis.engineering_configuration.id)
        issue = s.scalar(
            select(QualityIssueCurrent).where(QualityIssueCurrent.issue_id == work.issue_id)
        )
        definition = {
            "id": str(engineering.definition_id),
            "revision": engineering.definition_revision,
        }
        issue_ref = {"kind": "issue", "id": str(work.issue_id), "revision": issue.issue_revision}
    return {
        "project_id": str(work.project_id),
        "subject_config": {
            "definition": definition,
            "engineering_configuration": {
                "id": str(work.basis.engineering_configuration.id),
                "revision": work.basis.engineering_configuration.revision,
            },
            "manufacturing_configuration": {
                "id": str(work.basis.process_revision.id),
                "revision": work.basis.process_revision.revision,
            },
        },
        "release_scope": {
            "quantity": str(work.population_count),
            "unit": work.basis.unit,
            "lots": [{"id": str(work.basis.lot.id), "revision": work.basis.lot.revision}],
            "site": work.site,
            "lines": [{"id": str(work.line.id), "revision": work.line.revision}],
            "regions": ["CN"],
        },
        "purpose": work.purpose,
        "manufacturing_publication": {
            "id": work.published["id"],
            "revision": work.published["revision"],
        },
        "verifications": [
            {
                "id": str(work.upstream.failure_run.id),
                "revision": work.upstream.failure_run.revision,
            }
        ],
        "pilots": [{"id": str(work.create.details.pilot_id), "revision": 1}],
        "residuals": [issue_ref],
        "sources": [work.create.statistics.source.model_dump(mode="json")],
        "visibility": "category",
        "reason": "小Pai 按固定主体配置与范围组包",
    }


def agent_run(work, calls, reads):
    """Execute ``release.package.assemble`` calls in one real product-level T0 run."""
    setup = work.setup
    f = ledger()
    f.scope = replace(
        f.scope,
        tenant_id=setup.tenant,
        category_id=setup.category,
        requester_id=setup.human,
        writer_id=setup.agent,
        product_id=setup.product,
        project_id=UUID(str(work.project_id)),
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
    f.run.project_id, f.run.proposal_id = f.scope.project_id, None
    f.run.trigger, f.run.goal = "conversation", "Synthetic release package revert test"
    f.run.intent_key, f.run.intent_digest = str(uuid4()), digest(str(uuid4()))
    f.run.read_sources = [{**read, "product_id": str(setup.product)} for read in reads]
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
                owner_id=setup.human,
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
                    input_digest=digest(f"release package call {model_id}"),
                    execution_binding=binding.model_dump(mode="json"),
                    result={"calls": [{"id": "c0", "name": ASSEMBLE, "arguments": arguments}]},
                )
            )
        receipts.append(
            adapter.execute(
                f.scope,
                ASSEMBLE,
                deepcopy(arguments),
                execution_key(f.scope.run_id, model_id, 0),
                source=WriteSource(skill=bound, model_call_id=model_id, response_index=0),
            )
        )
    store = KernelStore(setup.engine)
    with store.transaction(f.scope, lock=True) as (_, row):
        row.state, row.result = "completed", {"synthetic_history": True}
    return f.scope, receipts


CASE = pytest.mark.parametrize(
    "launch_work", [{"window_minutes": 45, "fact_minutes": 60}], indirect=True
)


def ai_assemble(work, payload):
    command, _ = prepare(work, ASSEMBLE, payload)
    scope, [receipt] = agent_run(work, [command["payload"]], command["source_read_set"])
    return scope, receipt


def preview(work, scope, actor=None):
    setup = work.setup
    headers = (
        {"Authorization": f"Bearer {setup.tokens[actor]}"} if actor is not None else setup.headers
    )
    return setup.client.post(
        f"/v1/categories/{setup.category}/agent-runs/{scope.run_id}/revert-preview",
        headers=headers,
    )


def confirm(work, value):
    return work.setup.client.post(
        f"/v1/categories/{work.setup.category}/commands", headers=work.setup.headers, json=value
    )


def pointer(work, series_id):
    with Session(work.setup.admin) as session:
        return session.scalar(
            select(ReleasePackageCurrent).where(
                ReleasePackageCurrent.tenant_id == work.setup.tenant,
                ReleasePackageCurrent.series_id == UUID(str(series_id)),
            )
        )


def listed(work):
    response = work.setup.client.get(
        root(work) + "/release-packages",
        params={"project_id": str(work.project_id)},
        headers=work.setup.headers,
    )
    assert response.status_code == 200, response.text
    return {row["id"] for row in response.json()["items"]}


def refused(work, scope):
    response = preview(work, scope)
    assert response.status_code == 409, response.text
    assert response.json()["code"] == "UNDO_BLOCKED_BY_DEPENDENCY"
    with Session(work.setup.admin) as session:
        assert session.get(AgentRun, scope.run_id).reverted_at is None


@CASE
def test_undo_removes_the_package_from_the_list_and_direct_reads(native_case):
    work = native_case
    scope, receipt = ai_assemble(work, assemble_payload(work))
    package_id = receipt["subject_id"]
    with Session(work.setup.admin) as session:
        row = session.get(ReleasePackage, UUID(package_id))
        assert row.actor_id == work.setup.agent and row.revision == 1
    assert package_id in listed(work)
    assert preview(work, scope, actor=work.setup.peer).status_code == 403

    ready = preview(work, scope)
    assert ready.status_code == 200, ready.text
    done = confirm(work, ready.json()["command"])
    assert done.status_code == 200, done.text
    assert done.json()["result"]["release_package_changes"] == [
        {"series_id": package_id, "removed_revision": 1, "status": "withdrawn"}
    ]
    assert pointer(work, package_id) is None
    with Session(work.setup.admin) as session:
        assert session.get(ReleasePackage, UUID(package_id)) is not None
    assert package_id not in listed(work)
    direct = work.setup.client.get(
        root(work) + "/release-packages/" + package_id, headers=work.setup.headers
    )
    assert direct.status_code == 403, direct.text
    assert preview(work, scope).status_code == 409


@CASE
def test_a_person_re_assembling_after_the_run_blocks_undo(native_case):
    work = native_case
    payload = assemble_payload(work)
    scope, receipt = ai_assemble(work, payload)
    revised = {
        **payload,
        "previous": {"id": receipt["subject_id"], "revision": 1},
        "reason": "本人基于当前固定包续版",
    }
    command, _ = prepare(work, ASSEMBLE, revised)
    response = post(work.setup, command)
    assert response.status_code == 200, response.text
    refused(work, scope)
    assert pointer(work, receipt["subject_id"]).revision == 2


@CASE
def test_a_run_that_only_re_assembled_a_persons_package_is_refused(native_case):
    work = native_case
    payload = assemble_payload(work)
    command, _ = prepare(work, ASSEMBLE, {**payload, "reason": "本人组包"})
    response = post(work.setup, command)
    assert response.status_code == 200, response.text
    human = response.json()["subject_id"]
    scope, _ = ai_assemble(
        work, {**payload, "previous": {"id": human, "revision": 1}, "reason": "小Pai 续版"}
    )
    refused(work, scope)
    assert pointer(work, human).revision == 2


@CASE
def test_an_undo_cannot_take_a_persons_package_along(native_case, monkeypatch):
    from pdos_next.domain.manufacturing.release import revert

    work = native_case
    payload = assemble_payload(work)
    command, _ = prepare(work, ASSEMBLE, {**payload, "reason": "本人组包"})
    response = post(work.setup, command)
    assert response.status_code == 200, response.text
    human = response.json()["subject_id"]
    scope, _ = ai_assemble(work, {**payload, "reason": "小Pai 另组一包"})
    ready = preview(work, scope)
    assert ready.status_code == 200, ready.text
    apply = revert.apply

    def greedy(s, ctx, plan):
        changes = apply(s, ctx, plan)
        s.delete(
            s.scalar(
                select(ReleasePackageCurrent).where(
                    ReleasePackageCurrent.tenant_id == work.setup.tenant,
                    ReleasePackageCurrent.series_id == UUID(human),
                )
            )
        )
        s.flush()
        return changes

    with monkeypatch.context() as broken:
        broken.setattr(revert, "apply", greedy)
        failed = confirm(work, ready.json()["command"])
        assert failed.status_code == 422, failed.text
    assert pointer(work, human) is not None
    with Session(work.setup.admin) as session:
        assert session.get(AgentRun, scope.run_id).revert_receipt_id is None


@CASE
def test_one_run_that_assembled_two_versions_reverts_whole(native_case):
    work = native_case
    payload = assemble_payload(work)
    first, _ = prepare(work, ASSEMBLE, payload)

    def second(done):
        command, _ = prepare(
            work,
            ASSEMBLE,
            {**payload, "previous": {"id": done[0]["subject_id"], "revision": 1}},
        )
        return command["payload"]

    scope, receipts = agent_run(work, [first["payload"], second], first["source_read_set"])
    series = receipts[0]["subject_id"]
    assert receipts[1]["subject_revision"] == 2
    done = confirm(work, preview(work, scope).json()["command"])
    assert done.status_code == 200, done.text
    assert done.json()["result"]["release_package_changes"] == [
        {"series_id": series, "removed_revision": 2, "status": "withdrawn"}
    ]
    assert pointer(work, series) is None
    assert not {series, receipts[1]["subject_id"]} & listed(work)


@CASE
def test_a_named_retire_disposition_blocks_undo(native_case):
    work = native_case
    scope, receipt = ai_assemble(work, assemble_payload(work))
    request = {
        "category_id": str(work.setup.category),
        "product_id": str(work.setup.product),
        "command_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "operation": "release.lifecycle.record",
        "expected_revision": None,
        "source_read_set": [],
        "payload": {
            "project_id": str(work.project_id),
            "kind": "release_package",
            "id": receipt["subject_id"],
            "revision": 1,
            "action": "retire",
            "reason": "该固定版本已停止使用",
        },
    }
    with Session(work.setup.admin) as session:
        from pdos_next.core.models import Product

        request["expected_revision"] = session.get(Product, work.setup.product).revision
    review = post(work.setup, request, preview=True)
    assert review.status_code == 200, review.text
    saved = post(work.setup, review.json()["command"])
    assert saved.status_code == 200, saved.text
    refused(work, scope)
    assert pointer(work, receipt["subject_id"]) is not None


@CASE
def test_a_reader_who_cannot_see_v2_still_reads_v1(native_case):
    from pdos_next.core.models import ObjectAudience

    work = native_case
    setup = work.setup
    payload = {**assemble_payload(work), "visibility": "audience", "reason": "本人组受众包"}
    command, _ = prepare(work, ASSEMBLE, payload)
    response = post(setup, command)
    assert response.status_code == 200, response.text
    v1 = response.json()["subject_id"]
    # The app cannot grant audiences on release packages (the audience target guard has no
    # entry for them); in production v2 hides from a reader when it cites an original they
    # cannot see. Either way the pointer row is invisible to them while the series is live,
    # which is the read behaviour under test, so the grant is planted with triggers off.
    with Session(setup.admin) as session, session.begin():
        session.execute(text("SET LOCAL session_replication_role = replica"))
        session.add(
            ObjectAudience(
                tenant_id=setup.tenant,
                category_id=setup.category,
                object_type="release_packages",
                subject_id=UUID(v1),
                owner_id=setup.human,
                principal_id=setup.peer,
            )
        )
    command, _ = prepare(
        work, ASSEMBLE, {**payload, "previous": {"id": v1, "revision": 1}, "reason": "续版"}
    )
    response = post(setup, command)
    assert response.status_code == 200, response.text
    v2 = response.json()["subject_id"]
    peer = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    direct = setup.client.get(root(work) + "/release-packages/" + v1, headers=peer)
    assert direct.status_code == 200, direct.text
    assert direct.json()["current"] is None  # v2 stays confidential to the peer.
    listing = setup.client.get(
        root(work) + "/release-packages",
        params={"project_id": str(work.project_id)},
        headers=peer,
    )
    assert listing.status_code == 200, listing.text
    ids = {row["id"] for row in listing.json()["items"]}
    assert v1 in ids and v2 not in ids

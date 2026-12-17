"""D982: whole-run undo of 小Pai's proposal item patches (append-only compensation)."""
# ruff: noqa: F811 -- pytest injects the explicitly re-exported shared fixture

from copy import deepcopy
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from pdos_next.agent.kernel.bindings import SkillBinding, WriteSource, execution_key
from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Claim, Receipt
from pdos_next.core.service import digest
from pdos_next.domain.categories.preproject.category_models import KnowledgeCurrent, KnowledgeEntry
from pdos_next.domain.categories.preproject.evidence_models import EvidenceLink
from pdos_next.domain.categories.preproject.models import (
    Proposal,
    ProposalItem,
    ProposalItemVersion,
    ProposalRevision,
)
from tests.categories.preproject.test_evidence_commands_pg import evidence_request, source_rows
from tests.categories.preproject.test_evidence_revert_pg import (
    ai_evidence_run,
    revert_preview,
)
from tests.categories.preproject.test_g0 import create, decide_request, post, read, save, submit
from tests.categories.preproject.test_g0 import work as work
from tests.categories.preproject.test_material_proofs_pg import human_session
from tests.categories.preproject.test_review_fixes import agent_fixture


def section(text, item_id=None, base_version=None):
    op = {"kind": "section", "content": {"key": "summary", "text": text}}
    if item_id:
        op |= {"item_id": item_id, "base_version": base_version}
    return op


def ai_patch(work, proposal_id, ops):
    args = {"proposal_id": proposal_id, "ops": ops}
    f = agent_fixture(work, "proposal.item.patch", args, proposal_id)
    key = execution_key(f.scope.run_id, f.source.model_call_id, f.source.response_index)
    f.adapter.execute(f.scope, "proposal.item.patch", args, key, source=f.source)
    return f


def revert(work, run_id):
    checked = work.client.post(
        f"/v1/categories/{work.category}/agent-runs/{run_id}/revert-preview",
        headers=work.headers,
    )
    if checked.status_code != 200:
        return checked
    return post(work, checked.json()["command"])


def versions(work, item_id):
    fields = ("version", "kind", "content", "source_refs", "removed", "origin")
    fields += ("writer_id", "run_id", "receipt_id")
    with human_session(work) as s:
        return [
            SimpleNamespace(**{name: getattr(row, name) for name in fields})
            for row in s.scalars(
                select(ProposalItemVersion)
                .where(ProposalItemVersion.item_id == UUID(str(item_id)))
                .order_by(ProposalItemVersion.version)
            )
        ]


def ai_items(work, proposal_id, run_id):
    return [i for i in read(work, proposal_id).json()["items"] if i["run_id"] == str(run_id)]


def test_created_item_is_removed_by_one_human_version_and_revision(work):
    proposal_id, _ = create(work)
    f = ai_patch(work, proposal_id, [section("AI 新建条目")])
    [item] = ai_items(work, proposal_id, f.scope.run_id)
    with human_session(work) as s:
        before = s.get(Proposal, UUID(proposal_id)).revision
    done = revert(work, f.scope.run_id)
    assert done.status_code == 200, done.text
    receipt_id = UUID(done.json()["id"])
    v1, v2 = versions(work, item["item_id"])
    assert v1.origin == "ai_draft" and v1.receipt_id != receipt_id  # history kept
    assert v2.version == 2 and v2.removed and v2.source_refs == []
    assert v2.origin == "human" and v2.writer_id == work.human and v2.run_id is None
    assert v2.receipt_id == receipt_id and v2.content == v1.content
    with human_session(work) as s:
        pointer = s.get(ProposalItem, UUID(item["item_id"]))
        assert pointer.removed and pointer.current_version == 2
        assert s.get(Proposal, UUID(proposal_id)).revision == before + 1
        revision = s.scalar(
            select(ProposalRevision).where(ProposalRevision.receipt_id == receipt_id)
        )
        assert revision.run_id is None and revision.actor_id == work.human
        assert revision.changed_items == [{"item_id": item["item_id"], "version": 2}]
        result = s.get(Receipt, receipt_id).result
        assert result["proposal_item_changes"]["items"] == [
            {"item_id": item["item_id"], "version": 2, "restored_version": None, "removed": True}
        ]
        assert s.get(AgentRun, f.scope.run_id).revert_receipt_id == receipt_id
    assert all(i["item_id"] != item["item_id"] for i in read(work, proposal_id).json()["items"])
    again = revert(work, f.scope.run_id)
    assert again.status_code in {409, 422}, again.text


def test_changed_item_gets_its_previous_version_back_and_older_run_is_then_blocked(work):
    proposal_id, _ = create(work)
    first = ai_patch(work, proposal_id, [section("第一次草稿")])
    [item] = ai_items(work, proposal_id, first.scope.run_id)
    second = ai_patch(work, proposal_id, [section("第二次改写", item["item_id"], item["version"])])
    done = revert(work, second.scope.run_id)
    assert done.status_code == 200, done.text
    v1, v2, v3 = versions(work, item["item_id"])
    assert v2.run_id == second.scope.run_id
    assert (v3.content, v3.kind, v3.source_refs, v3.removed) == (
        v1.content,
        v1.kind,
        v1.source_refs,
        False,
    )
    assert v3.origin == "human" and v3.receipt_id == UUID(done.json()["id"])
    current = next(
        i for i in read(work, proposal_id).json()["items"] if i["item_id"] == item["item_id"]
    )
    assert current["content"]["text"] == "第一次草稿" and current["version"] == 3
    # The first run's item now has later versions by someone else: the whole undo is refused.
    blocked = revert(work, first.scope.run_id)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "UNDO_BLOCKED_BY_DEPENDENCY"
    assert len(versions(work, item["item_id"])) == 3


def drafting_call(work, run_id, operation, arguments):
    """A further model call of the evidence run, with the same disclosed drafting skill."""
    with Session(work.admin) as s, s.begin():
        model = next(
            row
            for row in s.scalars(
                select(AgentToolCall).where(
                    AgentToolCall.run_id == run_id, AgentToolCall.tool == "model"
                )
            )
            if (row.result or {}).get("calls", [{}])[0].get("name") == "evidence.link.create"
        )
        row = AgentToolCall(
            id=uuid4(),
            tenant_id=work.tenant,
            run_id=run_id,
            call_key=str(uuid4()),
            input_digest=digest(arguments),
            tool="model",
            state="completed",
            execution_binding=model.execution_binding,
            result={"calls": [{"name": operation, "arguments": arguments}]},
        )
        s.add(row)
        skill = SkillBinding.model_validate(model.execution_binding["loaded_skills"][-1])
        identity = row.id
    return WriteSource(skill=skill, model_call_id=identity, response_index=0)


def execute(work, evidence, operation, arguments):
    source = drafting_call(work, evidence.run_id, operation, arguments)
    return evidence.fixture.adapter.execute(
        evidence.fixture.scope,
        operation,
        arguments,
        execution_key(evidence.run_id, source.model_call_id, 0),
        source=source,
    )


def test_mixed_claim_link_and_item_run_reverts_together(work, monkeypatch):
    evidence = ai_evidence_run(work, monkeypatch)
    execute(
        work,
        evidence,
        "proposal.item.patch",
        {"proposal_id": evidence.proposal_id, "ops": [section("同一运行的新条目")]},
    )
    [item] = ai_items(work, evidence.proposal_id, evidence.run_id)
    # The run also cites its claim on the item it created: that link targets a version
    # the undo then compensates (s0_1022 relaxes the link atom for exactly this).
    link = execute(
        work,
        evidence,
        "evidence.link.create",
        {
            "evidence": {"type": "claim", "id": evidence.claim["subject_id"], "version": 1},
            "target": {"type": "proposal_item", "id": item["item_id"], "version": item["version"]},
            "relation": "supports",
        },
    )
    assert source_rows(work, evidence.proposal_id) == [(str(evidence.source), 1, 2, "shared")]
    # Then the same run rewrites that item: its own link is on an older version now,
    # which the undo still reverts together (agy D982 review, finding 3).
    execute(
        work,
        evidence,
        "proposal.item.patch",
        {
            "proposal_id": evidence.proposal_id,
            "ops": [section("同一运行再改写", item["item_id"], item["version"])],
        },
    )
    checked = revert_preview(work, evidence)
    assert checked.status_code == 200, checked.text
    assert len(checked.json()["review"]["receipts"]) == 5
    done = post(work, checked.json()["command"])
    assert done.status_code == 200, done.text
    receipt_id = UUID(done.json()["id"])
    with human_session(work) as s:
        assert s.get(Claim, UUID(evidence.claim["subject_id"])).status == "reverted"
        for identity in (evidence.link["subject_id"], link["subject_id"]):
            assert s.get(EvidenceLink, UUID(identity)).reverted_by_receipt_id == receipt_id
        assert s.get(ProposalItem, UUID(item["item_id"])).removed
    assert source_rows(work, evidence.proposal_id) == evidence.before_sources


@pytest.mark.parametrize("dependency", ["human_edit", "submitted"])
def test_later_human_work_blocks_the_whole_undo(work, dependency):
    proposal_id, _ = create(work)
    f = ai_patch(work, proposal_id, [section("待撤回草稿")])
    [item] = ai_items(work, proposal_id, f.scope.run_id)
    if dependency == "human_edit":
        edited = post(
            work,
            evidence_request(
                work,
                "proposal.item.patch",
                {
                    "proposal_id": proposal_id,
                    "ops": [section("人工接手修改", item["item_id"], item["version"])],
                },
            ),
        )
        assert edited.status_code == 200, edited.text
    else:
        submit(work, proposal_id)
    before = deepcopy(read(work, proposal_id).json())
    blocked = revert(work, f.scope.run_id)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["code"] == "UNDO_BLOCKED_BY_DEPENDENCY"
    assert read(work, proposal_id).json() == before
    with human_session(work) as s:
        assert s.get(AgentRun, f.scope.run_id).reverted_at is None


def synthetic(work, run_id, rows):
    """Write history rows of a run with the provenance triggers off for this insert only."""
    with tenant_session(
        work.admin,
        work.tenant,
        actor_id=work.agent,
        requester_id=work.human,
        category_id=work.category,
    ) as s:
        s.execute(text("SET LOCAL session_replication_role = replica"))
        for row in rows(s):
            s.add(row)
            s.flush()


def receipt_row(work, run_id, operation, subject_type, subject_id, revision, actor):
    return Receipt(
        id=uuid4(),
        tenant_id=work.tenant,
        category_id=work.category,
        product_id=None,
        command_id=uuid4(),
        actor_id=actor,
        requester_id=work.human,
        operation=operation,
        subject_type=subject_type,
        subject_id=subject_id,
        subject_revision=revision,
        visibility="category",
        request_digest=digest(str(uuid4())),
        intent_digest=digest(str(uuid4())),
        agent_run_id=run_id,
        result={},
    )


def test_run_that_also_added_category_knowledge_reverts_both(work):
    proposal_id, _ = create(work)
    f = ai_patch(work, proposal_id, [section("与知识同一运行")])
    [item] = ai_items(work, proposal_id, f.scope.run_id)
    lineage = uuid4()

    def knowledge(s):
        receipt = receipt_row(
            work,
            f.scope.run_id,
            "category.knowledge.add",
            "category_knowledge",
            lineage,
            1,
            work.agent,
        )
        entry = KnowledgeEntry(
            id=uuid4(),
            tenant_id=work.tenant,
            category_id=work.category,
            lineage_id=lineage,
            version=1,
            action="add",
            kind="boundary",
            content={"text": "合成边界"},
            regions=[],
            source_refs=[],
            origin="ai_draft",
            writer_id=work.agent,
            run_id=f.scope.run_id,
            receipt_id=receipt.id,
        )
        current = KnowledgeCurrent(
            tenant_id=work.tenant,
            category_id=work.category,
            lineage_id=lineage,
            kind="boundary",
            current_entry_id=entry.id,
            current_version=1,
            status="active",
            origin="ai_draft",
        )
        return [receipt, entry, current]

    synthetic(work, f.scope.run_id, knowledge)
    done = revert(work, f.scope.run_id)
    assert done.status_code == 200, done.text
    with human_session(work) as s:
        assert s.get(ProposalItem, UUID(item["item_id"])).removed
        assert s.get(KnowledgeCurrent, (work.tenant, lineage)).status == "withdrawn"


def test_item_a_person_confirmed_from_the_run_refuses_the_whole_undo(work):
    proposal_id, _ = create(work)
    f = ai_patch(work, proposal_id, [section("候选前草稿")])
    [item] = ai_items(work, proposal_id, f.scope.run_id)
    with human_session(work) as s:
        revision = s.get(Proposal, UUID(proposal_id)).revision

    def confirmed(s):
        receipt = receipt_row(
            work,
            f.scope.run_id,
            "proposal.item.patch",
            "proposal",
            UUID(proposal_id),
            revision + 1,
            work.human,
        )
        version = ProposalItemVersion(
            id=uuid4(),
            tenant_id=work.tenant,
            category_id=work.category,
            proposal_id=UUID(proposal_id),
            item_id=UUID(item["item_id"]),
            version=2,
            kind="section",
            content={"key": "summary", "text": "本人确认的候选"},
            source_refs=[],
            origin="ai_draft",
            writer_id=work.agent,
            run_id=f.scope.run_id,
            confirmed_by=work.human,
            receipt_id=receipt.id,
        )
        pointer = s.get(ProposalItem, UUID(item["item_id"]))
        pointer.current_version = 2
        return [receipt, version]

    synthetic(work, f.scope.run_id, confirmed)
    blocked = revert(work, f.scope.run_id)
    # run_store already refuses a run holding a requester-confirmed proposal receipt
    # (403, as for every candidate type outside its closed list); proposal_revert
    # would say 409. Either way nothing is reverted.
    assert blocked.status_code in {403, 409}, blocked.text
    with human_session(work) as s:
        assert s.get(AgentRun, f.scope.run_id).reverted_at is None
        assert s.get(ProposalItem, UUID(item["item_id"])).current_version == 2


@pytest.mark.parametrize("submitted_after_run", [False, True])
def test_returned_proposal_undo_follows_the_submission_order(work, submitted_after_run):
    proposal_id, _ = create(work)
    if not submitted_after_run:
        submit(work, proposal_id)
        save(work, decide_request(work, proposal_id, outcome="returned"), actor=work.peer)
    f = ai_patch(work, proposal_id, [section("退回后的修改")])
    if submitted_after_run:
        submit(work, proposal_id)
        save(work, decide_request(work, proposal_id, outcome="returned"), actor=work.peer)
    assert read(work, proposal_id).json()["status"] == "returned"
    response = revert(work, f.scope.run_id)
    if submitted_after_run:
        assert response.status_code == 409, response.text
        assert response.json()["code"] == "UNDO_BLOCKED_BY_DEPENDENCY"
    else:
        assert response.status_code == 200, response.text

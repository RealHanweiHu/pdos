"""D712 end-to-end generic confirmation candidates on real PostgreSQL (no model calls).

Covers:
1. Category-scoped generic candidate (`evidence.claim.withdraw`): prepare -> candidate feed ->
   要我决定 (`run-decisions`) -> preview -> batch package confirm -> adopted receipt & DB effect.
2. Product-scoped generic candidate (`product.definition.update`): prepare -> preview -> confirm,
   plus cancelled-run refusal, tampered-payload refusal, and unverified-intent fallback.
3. Team scope note generic candidate (`scope_note.save`, D503/D581): prepare -> preview -> confirm
   with `generated_by="xiaopai_drafted"` and `run_id` preserved.
"""

from copy import deepcopy
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings import generic_candidates
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.bindings import execution_key
from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.core.models import Category, Claim
from pdos_next.domain.categories.products.models import DefinitionRevision
from pdos_next.domain.knowledge.scope_notes.models import ScopeNoteVersion
from tests.agent.kernel.test_candidate_package_pg import decisions, group, package, previewed
from tests.agent.kernel.test_domain_candidates_pg import read
from tests.categories.products.test_definition_item_commands_pg import confirmed, draft
from tests.categories.products.test_definition_item_revert_pg import agent_fixture


def _post_command(setup, operation, payload, *, product_id=None, expected_revision=None):
    with Session(setup.admin) as s:
        rev = (
            expected_revision
            if expected_revision is not None
            else s.get(Category, setup.category).revision
        )
    body = {
        "command_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "operation": operation,
        "category_id": str(setup.category),
        "product_id": str(product_id) if product_id else None,
        "expected_revision": rev,
        "source_read_set": [],
        "payload": payload,
    }
    resp = setup.client.post(
        f"/v1/categories/{setup.category}/commands", headers=setup.headers, json=body
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def test_generic_claim_withdraw_reaches_candidates_run_decisions_and_package_confirm(setup):
    artifact = _post_command(
        setup,
        "evidence.artifact.register",
        {
            "title": "D712 合成原文",
            "source_label": "合成资料",
            "content": "Synthetic exact generic candidate evidence",
            "visibility": "category",
        },
    )
    claim = _post_command(
        setup,
        "evidence.claim.record",
        {
            "source": {
                "kind": "artifact",
                "id": artifact["subject_id"],
                "version": 1,
                "locator": "line:1",
                "quote": "Synthetic exact generic candidate evidence",
            },
            "nature": "extracted",
            "availability": "known",
            "content": {"text": "待撤回的合成事实"},
        },
    )
    arguments = {
        "claim_id": claim["subject_id"],
        "expected_version": 1,
        "reason": "原文版本已作废，撤回该来源事实",
    }
    f = agent_fixture(
        setup,
        arguments,
        operation="evidence.claim.withdraw",
        skill_key="proposal_drafting",
        product_bound=False,
    )
    bootstrap = Bootstrap(setup.engine)
    bootstrap.route = lambda *_: f.route
    intent_key = execution_key(f.scope.run_id, f.model.id, 0)

    prepared = bootstrap.prepare_candidate(
        f.scope,
        bootstrap.registry.get("evidence.claim.withdraw"),
        arguments,
        intent_key,
    )
    assert prepared["state"] == "candidate"
    assert prepared["write_tier"] == "T1"
    assert prepared["requires_human"] is True
    assert prepared["event_id"]

    # Idempotent replay returns the exact same event_id without duplicating AgentEvent.
    assert (
        bootstrap.prepare_candidate(
            f.scope,
            bootstrap.registry.get("evidence.claim.withdraw"),
            arguments,
            intent_key,
        )
        == prepared
    )

    # Candidate feed exposes server-authored label & title.
    listed = read(setup, f)
    assert listed.status_code == 200, listed.text
    [item] = listed.json()["items"]
    assert item["event_id"] == prepared["event_id"]
    assert item["kind"] == "generic"
    assert item["state"] == "pending"
    assert item["command"] == prepared["command"]
    assert item["summary"] == {
        "label": "撤回来源事实",
        "title": "原文版本已作废，撤回该来源事实",
    }

    # Appears in 要我决定 (`run-decisions`) and is package-eligible.
    run_card = group(decisions(setup), f.scope.run_id)
    assert run_card is not None
    [entry] = run_card["candidates"]
    assert entry["event_id"] == prepared["event_id"]
    assert entry["kind"] == "generic"
    assert entry["package"] is True
    assert entry["write_tier"] == "T1"
    assert entry["summary"] == item["summary"]

    # Preview and confirm via the existing candidate package endpoint.
    confirmed_cmd = previewed(setup, prepared["command"])
    result = package(
        setup, f, [{"event_id": prepared["event_id"], "command": confirmed_cmd}]
    )
    assert result.status_code == 200, result.text
    body = result.json()
    assert body["adopted"] == 1 and body["failed"] == 0 and body["refused"] == 0
    receipt_id = body["items"][0]["receipt"]["id"]

    # Claim is withdrawn in DB and candidate resolves as adopted with receipt.
    with Session(setup.admin) as s:
        row = s.get(Claim, UUID(claim["subject_id"]))
        assert row.status == "withdrawn"
    [after] = read(setup, f).json()["items"]
    assert after["state"] == "adopted" and after["command"] is None
    assert after["receipt"]["id"] == receipt_id
    assert group(decisions(setup), f.scope.run_id) is None


def test_generic_product_definition_update_enforces_cancel_tamper_and_unverified_fallback(setup):
    definition_id, _ = draft(setup)
    arguments = {
        "definition_id": str(definition_id),
        "expected_definition_revision": 1,
        "title": "更新后的合成型号定义",
        "purpose": "核对 D712 通用确认卡对型号定义修订的支持",
        "use_cases": ["车载充气"],
        "requirements": ["噪音 <= 75 dB"],
        "constraints": ["12V 供电"],
        "exclusions": [],
        "unknowns": ["极端低温寿命待测"],
        "change_reason": "补全约束与未知项",
    }
    f = agent_fixture(
        setup,
        arguments,
        operation="product.definition.update",
        skill_key="gap_check",
        product_bound=True,
    )
    bootstrap = Bootstrap(setup.engine)
    bootstrap.route = lambda *_: f.route
    intent_key = execution_key(f.scope.run_id, f.model.id, 0)

    # 1. Unverified synthetic key keeps prior behavior: no event_id, zero AgentEvent written.
    unverified = bootstrap.prepare_candidate(
        f.scope,
        bootstrap.registry.get("product.definition.update"),
        arguments,
        "synthetic-unverified-key-" + str(uuid4()),
    )
    assert "event_id" not in unverified
    with Session(setup.admin) as s:
        assert (
            s.scalar(
                select(func.count())
                .select_from(AgentEvent)
                .where(
                    AgentEvent.run_id == f.scope.run_id,
                    AgentEvent.body["type"].astext == "domain_candidate",
                )
            )
            == 0
        )

    # 2. Verified model call records durable generic candidate.
    prepared = bootstrap.prepare_candidate(
        f.scope,
        bootstrap.registry.get("product.definition.update"),
        arguments,
        intent_key,
    )
    assert prepared["event_id"]
    [item] = read(setup, f).json()["items"]
    assert item["state"] == "pending" and item["kind"] == "generic"
    assert item["summary"]["label"] == "更新型号定义"
    assert item["summary"]["title"] == "更新后的合成型号定义"

    # 3. Tampered payload on preview is rejected by generic_candidates.check_command.
    tampered = deepcopy(prepared["command"])
    tampered["payload"]["title"] = "被篡改的定义标题"
    denied_tamper = setup.client.post(
        f"/v1/categories/{setup.category}/commands/preview",
        headers=setup.headers,
        json=tampered,
    )
    assert denied_tamper.status_code == 403, denied_tamper.text

    # 4. Preview succeeds on untampered command, then cancelling the run blocks execution.
    preview_resp = setup.client.post(
        f"/v1/categories/{setup.category}/commands/preview",
        headers=setup.headers,
        json=prepared["command"],
    )
    assert preview_resp.status_code == 200, preview_resp.text
    preview_cmd = preview_resp.json()["command"]

    with Session(setup.admin) as s, s.begin():
        run = s.get(AgentRun, f.scope.run_id)
        run.state, run.cancel_epoch = "cancelled", run.cancel_epoch + 1
    assert read(setup, f).json()["items"][0]["state"] == "cancelled"
    denied_cancel = setup.client.post(
        f"/v1/categories/{setup.category}/commands",
        headers=setup.headers,
        json=preview_cmd,
    )
    assert denied_cancel.status_code == 409, denied_cancel.text
    assert denied_cancel.json()["code"] == "CANCELLED_RUN"

    # A fresh active run prepares, previews, and saves the same definition update end-to-end.
    f2 = agent_fixture(
        setup,
        arguments,
        operation="product.definition.update",
        skill_key="gap_check",
        product_bound=True,
    )
    bootstrap2 = Bootstrap(setup.engine)
    bootstrap2.route = lambda *_: f2.route
    prepared2 = bootstrap2.prepare_candidate(
        f2.scope,
        bootstrap2.registry.get("product.definition.update"),
        arguments,
        execution_key(f2.scope.run_id, f2.model.id, 0),
    )
    saved, _ = confirmed(setup, prepared2["command"])
    assert saved["operation"] == "product.definition.update"
    with Session(setup.admin) as s:
        latest = s.scalar(
            select(DefinitionRevision)
            .where(DefinitionRevision.product_id == setup.product)
            .order_by(DefinitionRevision.revision.desc())
            .limit(1)
        )
        assert latest.title == "更新后的合成型号定义" and latest.revision == 2
    assert read(setup, f2).json()["items"][0]["state"] == "adopted"


def scope_note_candidate(setup, *, trigger="page"):
    """小Pai proposes one team memo (scope_note.save) in a Run with this trigger."""
    from dataclasses import replace

    from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
    from pdos_next.agent.kernel.bindings import SkillBinding
    from pdos_next.agent.kernel.disclosure import disclosure, skill_operations

    arguments = {
        "anchor": {"kind": "category", "id": str(setup.category)},
        "body": {
            "kind": "convention",
            "statement": "所有充气泵噪声指标统一按 1 米自由场声压级记录",
            "epistemic": "stated",
            "confirmation": "member_confirmed",
        },
        "evidence": [],
        "relations": [],
        "kept_similar": [],
    }
    f = agent_fixture(
        setup,
        arguments,
        operation="proposal.create",
        skill_key="proposal_drafting",
        product_bound=False,
        trigger=trigger,
    )
    base_skill = f.catalog._skills["proposal_drafting"]
    extended_skill = replace(
        base_skill,
        operations=frozenset((*base_skill.operations, "scope_note.save")),
    )
    from pdos_next.agent.session.models import AgentToolCall
    from pdos_next.core.service import digest

    load_id, model_id = uuid4(), uuid4()
    bound = SkillBinding(
        key=extended_skill.key,
        version=extended_skill.version,
        digest=extended_skill.digest,
        load_event_id=load_id,
    )
    disclosed = disclosure(
        f.registry, "main", skill_operations([extended_skill]), scope=f.scope
    )
    with Session(setup.admin) as s, s.begin():
        run = s.get(AgentRun, f.scope.run_id)
        run.versions = {
            **run.versions,
            "tool_definitions": {"main": digest(disclosed)},
        }
        next_seq = (
            s.scalar(
                select(func.coalesce(func.max(AgentEvent.sequence), 0)).where(
                    AgentEvent.run_id == f.scope.run_id
                )
            )
            + 1
        )
        s.add(
            AgentEvent(
                id=load_id,
                tenant_id=setup.tenant,
                run_id=f.scope.run_id,
                sequence=next_seq,
                body={
                    "type": "skill_loaded",
                    "key": extended_skill.key,
                    "version": extended_skill.version,
                    "digest": extended_skill.digest,
                    "isolation": "main",
                },
            )
        )
        s.add(
            AgentToolCall(
                id=model_id,
                tenant_id=setup.tenant,
                run_id=f.scope.run_id,
                call_key=str(uuid4()),
                input_digest=digest(arguments),
                tool="model",
                state="completed",
                execution_binding={
                    **f.model.execution_binding,
                    "loaded_skills": [bound.model_dump(mode="json")],
                    "tool_definitions_digest": digest(disclosed),
                },
                result={"calls": [{"name": "scope_note.save", "arguments": arguments}]},
            )
        )

    catalog = SkillCatalog()
    catalog._skills = {**catalog._skills, "proposal_drafting": extended_skill}
    bootstrap = Bootstrap(setup.engine)
    bootstrap.catalog = catalog
    bootstrap.route = lambda *_: f.route
    intent_key = execution_key(f.scope.run_id, model_id, 0)

    prepared = bootstrap.prepare_candidate(
        f.scope,
        bootstrap.registry.get("scope_note.save"),
        arguments,
        intent_key,
    )
    return f, prepared


def test_generic_scope_note_save_retains_xiaopai_drafted_provenance(setup):
    """D503 / D581: scope_note.save via generic candidate previews, saves, and stamps run_id."""
    f, prepared = scope_note_candidate(setup)
    assert prepared["event_id"]
    [item] = read(setup, f).json()["items"]
    assert item["kind"] == generic_candidates.KIND and item["state"] == "pending"
    assert item["summary"]["label"] == "团队备忘"
    assert "自由场声压级" in item["summary"]["title"]

    saved, _ = confirmed(setup, prepared["command"])
    assert saved["operation"] == "scope_note.save"
    with Session(setup.admin) as s:
        ver = s.scalar(
            select(ScopeNoteVersion).where(
                ScopeNoteVersion.receipt_id == UUID(saved["id"])
            )
        )
        assert ver is not None
        assert ver.generated_by == "xiaopai_drafted"
        assert ver.run_id == f.scope.run_id
    [adopted] = read(setup, f).json()["items"]
    assert adopted["state"] == "adopted" and adopted["receipt"]["id"] == saved["id"]

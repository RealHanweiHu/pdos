"""D725①: exempt T0 draft writes obey the withdrawal (>5%/20) and open quality-hold gates on
real PostgreSQL (no model calls). P241 dropped the >30% modification step-back.
"""

from types import SimpleNamespace
from uuid import uuid4

from sqlalchemy import select
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings import private_drafts
from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.governance import skill_quality
from pdos_next.agent.governance.skill_qualification import current_model
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.session.models import TenantSkillEnablement
from pdos_next.domain.categories.preproject.models import Proposal
from tests.agent.kernel.test_skill_qualification import (
    command,
    confirmed,
)
from tests.agent.kernel.test_skill_qualification import f as f  # noqa: F401
from tests.agent.kernel.test_skill_quality_pg import receipt, t0_run, withdraw_run
from tests.agent.kernel.test_transactions import human_session

SKILL = "rfq_extraction"
OPERATION = "proposal.item.patch"


def _enable_skill(f, key=SKILL):
    skill = SkillCatalog().configuration(key)
    confirmed(
        f,
        command(
            f,
            "ai.skill.enable",
            {
                "skill_key": skill.key,
                "expected_revision": 0,
                "enabled": True,
                "skill_version": skill.version,
                "skill_digest": skill.digest,
            },
        ),
    )
    return skill


def _private_draft(setup):
    proposal_id = uuid4()
    with Session(setup.admin) as s, s.begin():
        s.add(
            Proposal(
                id=proposal_id,
                tenant_id=setup.tenant,
                category_id=setup.category,
                owner_id=setup.human,
                title="合成私有草稿提案",
                brief="D725 质量降级隔离测试",
                entry_kind="new_product",
                target_kind="new_product",
                baseline_product_id=None,
                baseline_definition_id=None,
                baseline_definition_revision=None,
                customer_identities=[],
                visibility="private",
                effective_visibility="private",
                private_source_count=0,
                status="draft",
                revision=1,
                current_submission_id=None,
                context_refs=[],
                source_refs=[],
                context_hint=False,
                created_by_run_id=None,
            )
        )
    return RunScope(
        tenant_id=setup.tenant,
        requester_id=setup.human,
        writer_id=setup.agent,
        session_id=uuid4(),
        run_id=uuid4(),
        category_id=setup.category,
        product_id=None,
        proposal_id=proposal_id,
    )


def _model_version(setup):
    with human_session(setup) as s:
        return current_model(s, setup.tenant).metadata.model_version


def _is_exempt(setup, scope, skill, model_version):
    with human_session(setup) as s:
        return private_drafts.exempt(
            s, scope, skill, OPERATION, model_version=model_version, lock=True
        )


def test_unqualified_exempt_writes_step_back_when_withdrawal_exceeds_five_percent(f):
    skill = _enable_skill(f)
    scope = _private_draft(f.setup)
    model = _model_version(f.setup)

    # 19 runs with 5 withdrawn: window not full (N/A), still exempt.
    runs = [t0_run(f.setup, skill.version, model, skill=SKILL) for _ in range(19)]
    for run_id, _ in runs[:5]:
        withdraw_run(f.setup, run_id)
    assert _is_exempt(f.setup, scope, skill, model) is True

    # 20th run fills the 20-run window: 5/20 = 25% > 5% -> steps back immediately.
    t0_run(f.setup, skill.version, model, skill=SKILL)
    assert _is_exempt(f.setup, scope, skill, model) is False

    # Admin quality & qualification views expose the exempt breach status.
    quality = f.client.get(
        f"/v1/categories/{f.setup.category}/agent-skill-quality?skill_key={SKILL}",
        headers=f.setup.headers,
    )
    assert quality.status_code == 200, quality.text
    exemption = quality.json()["private_draft_exemption"]
    # P241 widened the list: every exempt operation this skill may write is shown.
    assert OPERATION in exemption["operations"]
    assert set(exemption["operations"]) <= set(private_drafts.RULES)
    assert exemption["active"] is False
    assert exemption["breach"] == "withdrawal"
    rules = {r["key"]: r for r in exemption["rules"]}
    assert rules["withdrawal"]["state"] == "breached" and rules["withdrawal"]["gating"] is True

    qual_view = f.client.get(
        f"/v1/categories/{f.setup.category}/agent-skill-qualification?skill_key={SKILL}",
        headers=f.setup.headers,
    )
    assert qual_view.status_code == 200, qual_view.text
    assert qual_view.json()["private_draft_exemption"]["breach"] == "withdrawal"

    # A new model or skill version starts its own fresh window while the breached one stays off.
    assert _is_exempt(f.setup, scope, skill, model + "-v2") is True
    assert _is_exempt(
        f.setup, scope, SimpleNamespace(key=skill.key, version="0.5.0-draft"), model
    ) is True
    assert _is_exempt(f.setup, scope, skill, model) is False


def test_p241_modification_over_thirty_percent_no_longer_steps_back(f):
    skill = _enable_skill(f)
    scope = _private_draft(f.setup)
    model = _model_version(f.setup)

    # 50 exempt writes across 5 runs (10 writes each); 15 human edits = 30.0% (not over).
    subjects = []
    for _ in range(5):
        _, wrote = t0_run(f.setup, skill.version, model, writes=10, skill=SKILL)
        subjects.extend(wrote)
    for subject in subjects[:15]:
        receipt(f.setup, actor=f.setup.human, subject=subject, operation="proposal.item.patch")
    assert _is_exempt(f.setup, scope, skill, model) is True

    # 16th human edit = 32.0% > 30%: P241 keeps the exemption (only withdrawal gates).
    receipt(f.setup, actor=f.setup.human, subject=subjects[15], operation="proposal.item.patch")
    assert _is_exempt(f.setup, scope, skill, model) is True
    with human_session(f.setup) as s:
        row = s.scalar(
            select(TenantSkillEnablement).where(
                TenantSkillEnablement.tenant_id == f.setup.tenant,
                TenantSkillEnablement.skill_key == SKILL,
            )
        )
        assert skill_quality.exempt_breach(s, f.setup.tenant, row, skill.version, model) is None


def test_open_quality_hold_also_blocks_private_draft_exemption(f):
    # Qualify rfq_extraction, trigger a critical_spot_check hold (does NOT set quality_paused),
    # and prove private_drafts.exempt refuses bypass through open_hold.
    skill = _enable_skill(f)
    scope = _private_draft(f.setup)
    model = _model_version(f.setup)

    qual_res = f.client.get(
        f"/v1/categories/{f.setup.category}/agent-skill-qualification?skill_key={SKILL}",
        headers=f.setup.headers,
    )
    assert qual_res.status_code == 200, qual_res.text
    current = qual_res.json()
    payload = {
        key: current[key]
        for key in ("skill_key", "skill_digest", "tool_digest", "model_digest", "prompt_digest")
    }
    _, batch_receipt, _ = confirmed(
        f,
        command(
            f,
            "ai.skill.review.record",
            {
                **payload,
                "personally_reviewed": True,
                "cases": [
                    {
                        "source_ref": f"synthetic:rfq-hold-{idx}",
                        "material_kind": "synthetic",
                        "conclusion": "本人核对通过。",
                        "severity": "none",
                    }
                    for idx in range(10)
                ],
            },
        ),
    )
    refs = [{"batch_id": batch_receipt["subject_id"], "index": idx} for idx in range(10)]
    confirmed(
        f,
        command(
            f,
            "ai.skill.qualify",
            {
                **payload,
                "expected_revision": current["revision"],
                "decision": "批准",
                "reason": "合成试点资格批准。",
                "case_refs": refs,
            },
        ),
    )
    t0_run(f.setup, skill.version, model, skill=SKILL)
    quality = f.client.get(
        f"/v1/categories/{f.setup.category}/agent-skill-quality?skill_key={SKILL}",
        headers=f.setup.headers,
    )
    sampled = [run["run_id"] for run in quality.json()["current"]["spot_check"]["runs"]]
    assert sampled
    confirmed(
        f,
        command(
            f,
            "ai.skill.spot_check.record",
            {
                "skill_key": SKILL,
                "run_id": sampled[0],
                "outcome": "critical_error",
                "critical_kinds": ["fabrication"],
                "note": "关键错误：合成核对失败。",
            },
        ),
    )
    with Session(f.setup.admin) as s:
        row = s.scalar(
            select(TenantSkillEnablement).where(
                TenantSkillEnablement.tenant_id == f.setup.tenant,
                TenantSkillEnablement.skill_key == SKILL,
            )
        )
        assert row.quality_paused is False  # Hold lives in agent_skill_quality_holds.
    assert _is_exempt(f.setup, scope, skill, model) is False

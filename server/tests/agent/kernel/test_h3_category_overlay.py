"""D789 (P219): Category Overlay pure-data mounting and per-category T0/T1 isolation."""

from datetime import UTC, datetime
from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.agent.domain_bindings.category_overlays import (
    CategoryOverlay,
    CategoryOverlayCatalog,
    CategoryOverlayRecord,
    compute_overlay_digest,
)
from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.governance import policy
from pdos_next.agent.kernel.prompts import PromptCatalog
from pdos_next.agent.kernel.skills import classify_skill_change
from pdos_next.agent.session.context_projection import combine_contracts, project


def test_default_overlay_catalog_loads_pure_data_and_validates_skills():
    skills = SkillCatalog()
    known = frozenset(item["key"] for item in skills.index)
    catalog = CategoryOverlayCatalog(known_skills=known)
    overlays = catalog.all_overlays()
    assert len(overlays) >= 1
    hit = catalog.get("smart_audio_reference", "rfq_extraction")
    assert hit is not None
    assert hit.business_fact is True
    assert hit.instruction is False
    assert len(hit.overlay_digest) == 64


def test_overlay_rejects_instruction_flag_and_python_files(tmp_path):
    with pytest.raises(ValidationError):
        CategoryOverlayRecord.model_validate(
            {
                "category_id": "cat-x",
                "skill_key": "rfq_extraction",
                "version": "0.1.0",
                "business_fact": True,
                "instruction": True,
                "checklist": ["must pass"],
            }
        )
    with pytest.raises(ValidationError):
        CategoryOverlayRecord.model_validate(
            {
                "category_id": "cat-x",
                "skill_key": "rfq_extraction",
                "version": "0.1.0",
                "business_fact": False,
                "instruction": False,
                "checklist": ["must pass"],
            }
        )
    (tmp_path / "bad_hook.py").write_text("x = 1\n")
    with pytest.raises(ValueError, match="Python files are forbidden"):
        CategoryOverlayCatalog(tmp_path)


def test_new_category_overlay_needs_only_yaml_data_and_preserves_skill_and_prefix(tmp_path):
    skills_before = SkillCatalog()
    skill = skills_before.configuration("rfq_extraction")
    prompt = PromptCatalog().active
    prefix_before, identity_before = prompt.compose(skills_before.index)

    cat_new = str(uuid4())
    (tmp_path / "ev_charger.yaml").write_text(
        f"""
overlays:
  - category_id: "{cat_new}"
    skill_key: rfq_extraction
    version: "1.0.0"
    business_fact: true
    instruction: false
    checklist:
      - 核对输入电压范围与漏电保护等级（Type A / Type B RCD）
    standards:
      - IEC 61851-1
    npi_focus:
      - DVT 完成 55C 满载温升与防水防尘 IP65 验证
    verified_scope_notes:
      - note_id: "note-ev-01"
        revision: 1
        statement: 充电桩未标注环境温度上限时必须显式标记未知。
        verified: true
"""
    )
    overlay_catalog = CategoryOverlayCatalog(
        tmp_path, known_skills=frozenset(item["key"] for item in skills_before.index)
    )
    ctx_payload, digests = overlay_catalog.mount_context(cat_new, [skill])
    assert ctx_payload is not None
    assert ctx_payload["business_fact"] is True
    assert ctx_payload["instruction"] is False
    assert digests["rfq_extraction"] == overlay_catalog.overlay_digest(cat_new, "rfq_extraction")

    # Dynamic context contract validates cleanly with zero issues or omissions.
    schema = combine_contracts(skills_before, [skill])
    projected, omitted, issues = project({"category_overlay": ctx_payload}, schema)
    assert "category_overlay" in projected
    assert omitted == []
    assert [i for i in issues if i["field"].startswith("/category_overlay")] == []

    # Skill digests and frozen prompt prefix remain bit-for-bit identical.
    skills_after = SkillCatalog()
    skill_after = skills_after.configuration("rfq_extraction")
    prefix_after, identity_after = prompt.compose(skills_after.index)
    assert skill_after.digest == skill.digest
    assert skill_after.contract_digest == skill.contract_digest
    assert skill_after.guidance_digest == skill.guidance_digest
    assert prefix_after == prefix_before
    assert identity_after == identity_before


def test_overlay_change_demotes_only_affected_category_to_t1(monkeypatch):
    tenant_id = uuid4()
    cat_a = uuid4()
    cat_b = uuid4()
    cat_c = uuid4()
    qual_id = uuid4()
    skill = SkillCatalog().configuration("rfq_extraction")

    overlay_a_v1 = CategoryOverlay(
        category_id=str(cat_a),
        skill_key="rfq_extraction",
        version="1.0.0",
        checklist=("检查项 A1",),
    )
    overlay_a_v2 = CategoryOverlay(
        category_id=str(cat_a),
        skill_key="rfq_extraction",
        version="1.1.0",
        checklist=("检查项 A1", "新增检查项 A2"),
    )
    overlay_b_v1 = CategoryOverlay(
        category_id=str(cat_b),
        skill_key="rfq_extraction",
        version="1.0.0",
        checklist=("检查项 B1",),
    )
    assert overlay_a_v1.overlay_digest != overlay_a_v2.overlay_digest
    assert classify_skill_change(
        skill.contract_digest, skill.guidance_digest, skill, overlay_changed=True
    ) == "overlay_only"

    prompt_digest = "a" * 64
    model_digest = "b" * 64
    tool_digest = "c" * 64
    row = SimpleNamespace(
        enabled=True,
        pilot=True,
        quality_paused=False,
        qualified_skill_digest=skill.digest,
        qualified_model_digest=model_digest,
        qualified_tool_digest=tool_digest,
        qualification_revoked=False,
        qualified_skill_version=skill.version,
        qualified_model_version="m-1",
        reviewed_by=uuid4(),
        reviewed_at=datetime.now(UTC),
        review_case_refs=[f"batch:{i}:prompt:{prompt_digest}" for i in range(10)],
        qualification_id=qual_id,
    )
    qual_record = SimpleNamespace(
        id=qual_id,
        after_snapshot={
            "category_overlays": {
                str(cat_a): overlay_a_v1.overlay_digest,
                str(cat_b): overlay_b_v1.overlay_digest,
            }
        },
    )

    class FakeSession:
        def scalar(self, *_args, **_kwargs):
            return row

        def get(self, _model, identity):
            return qual_record if identity == qual_id else None

    monkeypatch.setattr(
        "pdos_next.agent.governance.skill_qualification.is_pilot", lambda *a, **k: True
    )
    monkeypatch.setattr(
        "pdos_next.agent.governance.skill_quality.qualification_breach", lambda *a, **k: None
    )

    session = FakeSession()
    scope_a = SimpleNamespace(tenant_id=tenant_id, category_id=cat_a)
    scope_b = SimpleNamespace(tenant_id=tenant_id, category_id=cat_b)
    scope_c = SimpleNamespace(tenant_id=tenant_id, category_id=cat_c)

    # Initial state: cat_a (v1), cat_b (v1), and cat_c (no overlay) are all T0 qualified.
    assert policy.qualified(
        session, scope_a, skill, "m-1",
        model_digest=model_digest, tool_digest=tool_digest, prompt_digest=prompt_digest,
        overlay_digest=overlay_a_v1.overlay_digest,
    ) is True
    assert policy.qualified(
        session, scope_b, skill, "m-1",
        model_digest=model_digest, tool_digest=tool_digest, prompt_digest=prompt_digest,
        overlay_digest=overlay_b_v1.overlay_digest,
    ) is True
    assert policy.qualified(
        session, scope_c, skill, "m-1",
        model_digest=model_digest, tool_digest=tool_digest, prompt_digest=prompt_digest,
        overlay_digest=None,
    ) is True

    # After cat_a overlay changes to v2: ONLY cat_a demotes to T1 (False).
    assert policy.qualified(
        session, scope_a, skill, "m-1",
        model_digest=model_digest, tool_digest=tool_digest, prompt_digest=prompt_digest,
        overlay_digest=overlay_a_v2.overlay_digest,
    ) is False
    # cat_b and cat_c remain qualified (True)!
    assert policy.qualified(
        session, scope_b, skill, "m-1",
        model_digest=model_digest, tool_digest=tool_digest, prompt_digest=prompt_digest,
        overlay_digest=overlay_b_v1.overlay_digest,
    ) is True
    assert policy.qualified(
        session, scope_c, skill, "m-1",
        model_digest=model_digest, tool_digest=tool_digest, prompt_digest=prompt_digest,
        overlay_digest=None,
    ) is True

    # Adding verified DB scope note also changes effective digest deterministically.
    d_extra = compute_overlay_digest(
        overlay_a_v1,
        extra_verified_notes=({"note_id": "n1", "revision": 2, "statement": "已核实事实"},),
    )
    assert d_extra != overlay_a_v1.overlay_digest

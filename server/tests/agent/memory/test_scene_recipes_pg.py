"""Installed scene packages through the same scope assembly used by the Run host."""
import json

import pytest

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.agent.memory import scope_assemble
from tests.agent.memory.support import start
from tests.g0_fixture import create_g0_project
from tests.knowledge.scope_notes.support import anchor, save
from tests.knowledge.scope_notes.test_scope_note_context_pg import assemble, stored


@pytest.mark.parametrize(("key", "version", "anchors", "pinned", "notes", "recent"), [
    ("work_management", "0.1.15-draft", ["project"], False, 560, 400),
    ("proposal_drafting", "0.2.5-draft", ["proposal", "product", "category"], False, 700, 240),
    ("quality_issue", "0.1.4-draft", ["project", "category"], False, 600, 200),
    ("change_control", "0.1.3-draft", ["project", "product"], True, 500, 240),
])
def test_installed_scene_recipe(key, version, anchors, pinned, notes, recent):
    skill = SkillCatalog().load(key, None, lambda *_: True)
    assert skill.version == version
    assert scope_assemble.recipe([skill]) == {
        "scope_notes": {"anchors": anchors, "customer_tag": "same_only", "pinned_only": pinned,
                        "budget_tokens": notes},
        "scope_recent": {"budget_tokens": recent},
    }


def test_progressive_load_filters_real_notes_and_caps_the_merged_budget(setup, monkeypatch):
    project = create_g0_project(setup, visibility="category")
    project_anchor = anchor(setup, "project", project.project_id)
    pinned = save(setup, "变更通知按清单编号", at=project_anchor, product=project.product_id,
                  pinned=True)
    regular = save(setup, "先核对项目编号", at=project_anchor, product=project.product_id)
    category = save(setup, "评审资料使用统一模板")
    run, _ = start(setup, product_id=project.product_id, project_id=project.project_id)
    catalog = SkillCatalog()
    change = catalog.configuration("change_control")
    quality = catalog.configuration("quality_issue")

    def project_scene(skills, notes_limit, recent_limit):
        team, recent = assemble(setup, run, skills=skills)
        assert estimate_tokens(json.dumps(team, ensure_ascii=False)) <= notes_limit
        assert "不是业务事实" in team["label"] and "不能作为" in team["label"]
        if recent:
            assert recent["zone"] == "background"
            assert estimate_tokens(json.dumps(recent, ensure_ascii=False)) <= recent_limit
        return {item["note_id"] for item in team["conventions"]}

    initial = project_scene([], 800, 400)
    assert initial == {item["subject_id"] for item in (pinned, regular, category)}
    watermark = stored(setup, run)[scope_assemble.KEY]["recent"]["as_of"]
    assert project_scene([catalog.configuration("work_management")], 560, 400) == {
        pinned["subject_id"], regular["subject_id"]}
    assert project_scene([catalog.configuration("proposal_drafting")], 700, 240) == {
        category["subject_id"]}
    assert project_scene([change], 500, 240) == {pinned["subject_id"]}
    assert project_scene([change, quality], 600, 240) == initial
    snapshot = stored(setup, run)[scope_assemble.KEY]
    assert snapshot["recent"]["as_of"] == watermark
    assert "使用统一模板" not in json.dumps(snapshot, ensure_ascii=False)

    # Reference IDs stay frozen while the readable display metadata can grow.
    original = scope_assemble.entry

    def renamed_scope(session, row, labels):
        card = original(session, row, labels)
        card["scope"]["title"] = "范围名称" * 32
        return card

    monkeypatch.setattr(scope_assemble, "entry", renamed_scope)
    smaller = project_scene([change, quality], 600, 240)
    assert smaller < initial and stored(setup, run)[scope_assemble.KEY] == snapshot

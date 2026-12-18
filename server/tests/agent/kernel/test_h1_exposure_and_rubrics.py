"""Wave H1a CI guards (P218/P219): D780 exposure separation + zero orphan tools, D783 rubrics."""

import shutil
from pathlib import Path
from uuid import uuid4

import pytest
import yaml

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import HUMAN_ONLY, default_registry
from pdos_next.agent.kernel.disclosure import disclosed_names, disclosure, skill_operations
from pdos_next.agent.kernel.registry import ToolSpec
from pdos_next.agent.kernel.skills import SkillCatalog as BaseSkillCatalog
from pdos_next.agent.kernel.types import RunScope
from pdos_next.errors import DomainError

SKILLS_DIR = Path(__file__).resolve().parents[3] / "pdos_next" / "agent" / "skill_packages"


def _project_scope():
    return RunScope(
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        session_id=uuid4(),
        run_id=uuid4(),
        category_id=uuid4(),
        product_id=uuid4(),
        project_id=uuid4(),
    )


def _draft_skill_operations() -> dict[str, frozenset[str]]:
    drafts = {}
    for path in sorted((SKILLS_DIR / "drafts").glob("*.md")):
        text = path.read_text()
        if not text.startswith("---\n"):
            continue
        header = yaml.safe_load(text[4:].split("\n---", 1)[0])
        drafts[header["key"]] = frozenset(item["tool"] for item in header["allowed_operations"])
    return drafts


def test_d780_human_only_stays_in_domain_catalog_and_out_of_agent_space():
    registry = default_registry()
    assert {
        "professional.grant.record", "professional.grant.revoke", "category.policy_defaults.update",
        "work.outcome.bind", "work.stage.risk.cosign", "work.stage.condition.resolve",
        "quality.issue.recheck",
        "quality.capa.action.reassign", "quality.issue.close_no_action", "release.lifecycle.record",
        "project.owner.transfer", "project.close", "project.sustaining.open",
        "quality.issue.from_feedback",
        "build.end", "build.deviation.accept", "test.run.void",
        "certificate.record", "change.order.void", "change.order.rescope",
        # D996: computed by the named person on the page.
        "build.readiness.compute", "change.impact.compute", "cost.estimate.compute",
        "supply.kit.compute", "test.result.compute",
        # D974: the owner confirms kit by name on the start page.
        "build.kit.confirm",
        # D998 (P284): created by the named person on the page.
        "change.request.create", "product.definition.draft", "verification.request.create",
        "verification.schedule.propose", "quality.issue.create", "quality.capa.draft",
        "work.plan.propose",
        # P287: the knowledge commands lost their only (draft) skill owner.
        "knowledge.candidate.create", "knowledge.rule.publish",
        # P290: a published weekly report is withdrawn by a named person.
        "work.status_update.withdraw",
    } <= HUMAN_ONLY
    assert "work.stage.condition.resolve" in HUMAN_ONLY
    assert len(HUMAN_ONLY) == 63

    main_disclosable = {item["name"] for item in registry.definitions("main")}
    all_catalog = {spec.name for spec in registry.specs(include_human_only=True)}
    scope = _project_scope()

    for name in sorted(HUMAN_ONLY):
        assert name in all_catalog, f"{name} must stay in Domain Command Catalog"
        spec = registry.get(name)
        assert spec.exposure == "human_only"
        assert spec.requires_loaded_skill is True
        assert name not in main_disclosable
        assert name not in disclosed_names(registry, "main", {name}, scope=scope)
        with pytest.raises(DomainError) as refused:
            registry.authorize(scope, name, {}, {}, lambda *_: True)
        assert refused.value.code == "FORBIDDEN_SCOPE"
        assert refused.value.detail["reason_key"] == "human_only_command"


def test_d780_zero_orphan_skill_gated_tools_and_no_skill_references_human_only():
    registry = default_registry()
    catalog = SkillCatalog()
    catalog.validate_registry(registry)

    owned_active = skill_operations(
        [catalog.configuration(entry["key"]) for entry in catalog.index]
    )
    draft_ops = _draft_skill_operations()
    owned_all = owned_active | frozenset().union(*draft_ops.values())

    assert {
        "field.feedback.create",
        "field.feedback.locate",
        "field.feedback.action.record",
        "field.feedback.followup.link",
    } <= catalog.configuration("field_feedback").operations
    assert {
        "dingtalk.todos.read", "dingtalk.calendar.read", "dingtalk.directory.read",
    } <= catalog.configuration("dingtalk_workspace").operations
    assert "customer.sample.send" in catalog.configuration("release_handover").operations
    assert "project.create" in catalog.configuration("proposal_drafting").operations
    # P287: the removed experience_distillation draft was their only owner. Team memos
    # belong to work_management; the knowledge commands are the named person's own.
    assert {"scope_note.save", "scope_note.retire"} <= catalog.configuration(
        "work_management").operations
    assert {"knowledge.candidate.create", "knowledge.rule.publish"} <= HUMAN_ONLY

    # Every skill_gated tool in Agent Action Space must be owned by an active or draft skill.
    orphans = sorted(
        spec.name
        for spec in registry.specs(include_human_only=False)
        if "main" in spec.isolations
        and spec.exposure == "skill_gated"
        and spec.name not in owned_all
    )
    assert orphans == [], f"Orphan skill_gated tools without owning skill: {orphans}"

    # No active or draft skill may reference a human_only command.
    assert not (owned_all & HUMAN_ONLY)


HUMAN_PAGE_OPERATIONS = (
    "build.readiness.compute",
    "change.impact.compute",
    "cost.estimate.compute",
    "supply.kit.compute",
    "test.result.compute",
    # D998 (P284): created by the named person on the page.
    "change.request.create",
    "product.definition.draft",
    "verification.request.create",
    "verification.schedule.propose",
    "quality.issue.create",
    "quality.capa.draft",
    "work.plan.propose",
)


def test_no_skill_text_or_rubric_tells_xiaopai_to_run_a_page_operation():
    # The named person computes (P281 / D996) or creates (P284 / D998) these on the page; a
    # skill's purpose, body or rubric
    # that still names one would send 小Pai after a tool it can never call.
    for path in sorted([*SKILLS_DIR.rglob("*.md"), *SKILLS_DIR.rglob("*.yaml")]):
        text = path.read_text()
        named = [op for op in HUMAN_PAGE_OPERATIONS if op in text]
        assert not named, f"{path.name} still names {named}"


def test_d780_tool_spec_rejects_contradictory_exposure():
    with pytest.raises(ValueError, match="Unknown tool exposure"):
        ToolSpec(
            "x.bad", "d", {"type": "object"}, {"type": "object"}, "read", "READ", exposure="bad"
        )
    with pytest.raises(ValueError, match="human_only"):
        ToolSpec(
            "x.human", "d", {"type": "object"}, {"type": "object"}, "write", "T1",
            skill_gated=False, exposure="human_only",
        )
    with pytest.raises(ValueError, match="always-disclosed"):
        ToolSpec(
            "x.always", "d", {"type": "object"}, {"type": "object"}, "read", "READ",
            skill_gated=True, exposure="always",
        )
    with pytest.raises(ValueError, match="isolated subtasks"):
        ToolSpec(
            "x.iso", "d", {"type": "object"}, {"type": "object"}, "read", "READ",
            isolations=frozenset({"research"}), exposure="human_only",
        )


def test_d783_every_active_and_draft_skill_has_verified_rubric_section_and_build_fails_if_missing(
    tmp_path,
):
    catalog = SkillCatalog()
    catalog.validate_rubrics()

    # Every active and draft skill must resolve to a ### <key> heading in evaluation-rubric.md.
    rubric_text = (SKILLS_DIR / "evaluation-rubric.md").read_text()
    headings = {
        line.strip() for line in rubric_text.splitlines() if line.strip().startswith("### ")
    }
    expected_keys = {entry["key"] for entry in catalog.index} | set(_draft_skill_operations())
    assert len(catalog.index) == 21
    for key in sorted(expected_keys):
        assert f"### {key}" in headings, f"Missing §4 rubric heading for {key}"

    # Missing rubric section must fail catalog construction when require_rubrics=True.
    packages = tmp_path / "skills"
    shutil.copytree(SKILLS_DIR, packages)
    rubric_file = packages / "evaluation-rubric.md"
    rubric_file.write_text(
        rubric_file.read_text().replace("### build_execution", "### removed_section", 1)
    )
    with pytest.raises(ValueError, match="build_execution rubric section missing"):
        BaseSkillCatalog(packages, require_rubrics=True)

    # Disclosure with human_only forced in operations still never exposes it.
    registry = default_registry()
    assert not any(
        item["name"] in HUMAN_ONLY
        for item in disclosure(registry, "main", HUMAN_ONLY, scope=_project_scope())
    )

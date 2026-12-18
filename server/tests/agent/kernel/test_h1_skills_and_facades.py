"""Wave H1b contract & gate tests (P219): D781 pure-data bundles & 3-layer digest, D792 facades."""

import json
import shutil
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.agent.domain_bindings.primitive_facades import (
    FACADE_SUPERSEDED,
    INSPECT_KINDS,
    SEARCH_KINDS,
    available_kinds,
    resolve_facade_call,
)
from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.enterprise_search.schemas import SOURCE_TYPES
from pdos_next.agent.kernel.context_budget import measure
from pdos_next.agent.kernel.disclosure import disclosure
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.prompts import PromptCatalog
from pdos_next.agent.kernel.skills import SkillCatalog as BaseSkillCatalog
from pdos_next.agent.kernel.skills import classify_skill_change
from pdos_next.agent.kernel.types import RunScope, WireAgentOutput, reply_channels
from pdos_next.agent.session.conversation_acl import collect_call
from pdos_next.errors import DomainError

SKILLS_DIR = Path(__file__).resolve().parents[3] / "pdos_next" / "agent" / "skill_packages"


def _scope(*, category=False, project=False):
    return RunScope(
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        session_id=uuid4(),
        run_id=uuid4(),
        category_id=uuid4() if (category or project) else None,
        product_id=uuid4() if project else None,
        project_id=uuid4() if project else None,
    )


# --- D781: pure-data skill bundles, output_profile dedup, 3-layer digest ---


def test_d781_zero_duplicate_wire_output_schemas_and_zero_python_files_in_skills():
    assert list(SKILLS_DIR.rglob("*.py")) == []
    # None of the skill markdown or manifest files duplicate WireAgentOutput schema blocks.
    for path in (*SKILLS_DIR.glob("*.md"), *SKILLS_DIR.glob("*/manifest.yaml")):
        if path.name == "evaluation-rubric.md":
            continue
        raw = path.read_text()
        assert "title: WireAgentOutput" not in raw, f"{path.name} still duplicates WireAgentOutput"

    active_catalog = SkillCatalog()
    legacy_catalog = SkillCatalog(prompt_version="1.0.0")
    for key in (
        "category_framing",
        "dingtalk_workspace",
        "progress_intake",
        "proposal_drafting",
        "public_research",
        "work_management",
    ):
        active_skill = active_catalog.configuration(key)
        legacy_skill = legacy_catalog.configuration(key)
        assert active_skill.metadata["output_profile"] == "native_wire"
        assert active_skill.metadata["output_schema"] == reply_channels(
            SkillCatalog.answer_type, version=active_catalog.prompt_version
        )
        assert legacy_skill.metadata["output_schema"] == WireAgentOutput.model_json_schema()


def test_d781_directory_bundle_loads_references_and_rejects_python_files(tmp_path):
    packages = tmp_path / "skills"
    shutil.copytree(SKILLS_DIR, packages)
    references = packages / "field_feedback" / "references"
    references.mkdir()
    (references / "extra.md").write_text("合成附录")
    ff = SkillCatalog(packages).configuration("field_feedback")
    assert ff is not None
    assert ff.metadata["verifier_ids"] == ["artifact_sources_required", "citation_grounded"]
    # A reference slice is bundled but never part of the loaded body.
    assert ff.reference("extra.md") == "合成附录"
    assert "合成附录" not in ff.content

    # Nothing hands 小Pai a reference slice yet, so no shipped body may send it to one.
    shipped = SkillCatalog()
    assert all("references/" not in shipped.configuration(item["key"]).content
               for item in shipped.index)

    # Dropping a .py file inside skill packages must fail catalog load immediately.
    (packages / "field_feedback" / "verifiers.py").write_text("def bad(): pass\n")
    with pytest.raises(ValueError, match="pure data"):
        BaseSkillCatalog(packages)


def test_d781_three_layer_digest_separates_contract_from_guidance_and_overlay(tmp_path):
    packages = tmp_path / "skills"
    shutil.copytree(SKILLS_DIR, packages)
    base = SkillCatalog(packages).configuration("field_feedback")

    # 1. Guidance-only change (editing SKILL.md or references/) keeps contract_digest identical
    #    while changing guidance_digest and combined qualification digest (P219 §3.2).
    ref_file = packages / "field_feedback" / "references" / "classification-and-privacy.md"
    ref_file.parent.mkdir()
    ref_file.write_text("- 补充参考句。\n")
    after_guidance = SkillCatalog(packages).configuration("field_feedback")
    assert after_guidance.contract_digest == base.contract_digest
    assert after_guidance.guidance_digest != base.guidance_digest
    assert after_guidance.digest != base.digest
    assert (
        classify_skill_change(base.contract_digest, base.guidance_digest, after_guidance)
        == "guidance_only"
    )

    # 2. Overlay-only change when contract and guidance stay equal.
    assert (
        classify_skill_change(
            base.contract_digest, base.guidance_digest, base, overlay_changed=True
        )
        == "overlay_only"
    )
    assert classify_skill_change(base.contract_digest, base.guidance_digest, base) == "unchanged"

    # 3. Contract change (adding/removing an operation or changing verifier_ids) flips contract.
    manifest = packages / "field_feedback" / "manifest.yaml"
    manifest.write_text(
        manifest.read_text().replace("  - citation_grounded\n", "", 1)
    )
    after_contract = SkillCatalog(packages).configuration("field_feedback")
    assert after_contract.contract_digest != base.contract_digest
    assert (
        classify_skill_change(base.contract_digest, base.guidance_digest, after_contract)
        == "contract_changed"
    )

    # 4. Unregistered verifier_id or finish_policy is refused at catalog load.
    manifest.write_text(
        manifest.read_text().replace("artifact_sources_required", "nonexistent_verifier", 1)
    )
    with pytest.raises(ValueError, match="unregistered verifier_ids"):
        SkillCatalog(packages)


# --- D792: Always-on primitive facades & fixed admission <= 9,000 tokens ---


def test_d792_facade_primitives_shrink_fixed_admission_below_9000_and_keep_legacy_tools():
    registry = default_registry()
    prompts = PromptCatalog()
    baseline_prompt = prompts.version("2.0.1-p0-draft")
    h1_prompt = prompts.active
    assert baseline_prompt.capabilities.facade_primitives is False
    assert h1_prompt.version == "2.1.4-skill-first-draft"
    assert h1_prompt.capabilities.facade_primitives is True

    empty = [
        {"role": "user", "content": json.dumps({"goal": "", "context": {}}, ensure_ascii=False)}
    ]
    route = SimpleNamespace(context_window_tokens=70048, max_output_tokens=2048)

    # Legacy active prompt keeps existing always-on surface (never sees workspace.inspect/search).
    base_kernel = AgentKernel(None, registry, prompt=baseline_prompt)
    base_tools = disclosure(registry, "main", (), facade_primitives=False)
    base_names = {item["name"] for item in base_tools}
    assert "workspace.inspect" not in base_names and "workspace.search" not in base_names
    # 39 baseline + 3 D790 sandbox + 1 P226 project.status.read - 1 D853 work.commitment.read
    # D806 added project.tooling_progress.read, D814 project.changes.read and project.cost.read
    assert len(base_tools) == 45
    base_measure = measure(
        route, base_kernel.system, base_tools, empty, base_kernel.output_schema("main")
    )

    # H1 draft prompt shrinks Layer-0 surface to <= 10 primitives and <= 9,000 fixed admission.
    h1_kernel = AgentKernel(None, registry, prompt=h1_prompt)
    h1_tools = disclosure(registry, "main", (), facade_primitives=True)
    h1_names = {item["name"] for item in h1_tools}
    assert len(h1_tools) <= 10, sorted(h1_names)
    assert {"workspace.inspect", "workspace.search", "result.read", "skill.load"} <= h1_names
    assert not (h1_names & FACADE_SUPERSEDED)
    h1_measure = measure(route, h1_kernel.system, h1_tools, empty, h1_kernel.output_schema("main"))

    # P266: the outbound-letter rule (D325) moved the ceiling from 9,000 to 9,100.
    assert h1_measure["fixed_admission_tokens"] <= 9_100, h1_measure
    assert h1_measure["fixed_admission_tokens"] < base_measure["fixed_admission_tokens"] - 5_000

    # Veto rule (P219 §4): ALL underlying read/search tools remain registered until P195 A/B passes.
    for tool_name in sorted(FACADE_SUPERSEDED):
        assert registry.get(tool_name).name == tool_name


def test_d792_facade_narrows_kinds_by_scope_and_preserves_authorize_and_acl_closure():
    registry = default_registry()
    personal = _scope()
    category = _scope(category=True)
    project = _scope(project=True)

    # Dynamic scope-filtered kind enum: personal runs never see category/project kinds,
    # and ID/artifact-bound kinds stay hidden unless the bound RunScope carries those objects.
    personal_inspect = set(available_kinds(registry, "workspace.inspect", personal))
    category_inspect = set(available_kinds(registry, "workspace.inspect", category))
    project_inspect = set(available_kinds(registry, "workspace.inspect", project))
    full_scope = RunScope(
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        run_id=uuid4(),
        session_id=uuid4(),
        category_id=uuid4(),
        product_id=uuid4(),
        project_id=uuid4(),
        proposal_id=uuid4(),
        artifact_ids=frozenset({uuid4()}),
    )
    full_inspect = set(available_kinds(registry, "workspace.inspect", full_scope))
    assert personal_inspect < category_inspect < project_inspect < full_inspect
    assert full_inspect == set(INSPECT_KINDS)
    assert "build" not in personal_inspect and "category" not in personal_inspect
    assert "category" in category_inspect and "build" not in category_inspect
    assert "proposal" not in category_inspect and "analysis_bom_compare" not in category_inspect
    assert "proposal" in full_inspect and "analysis_bom_compare" in full_inspect

    personal_defs = {
        d["name"]: d
        for d in disclosure(registry, "main", (), scope=personal, facade_primitives=True)
    }
    assert set(personal_defs["workspace.inspect"]["parameters"]["properties"]["kind"]["enum"]) == (
        personal_inspect
    )
    project_def = next(
        d for d in disclosure(registry, "main", (), scope=project, facade_primitives=True)
        if d["name"] == "workspace.inspect"
    )
    assert "project_status" not in personal_defs["workspace.inspect"]["description"]
    assert "project_status:{}" in project_def["description"]
    assert "仅调此项" in project_def["description"]
    # The accepted source types are listed, so the model need not guess a filter value.
    source_types = personal_defs["workspace.search"]["parameters"]["properties"]["source_types"]
    assert source_types["items"]["enum"] == list(SOURCE_TYPES)
    search_kinds = personal_defs["workspace.search"]["parameters"]["properties"]["kind"]["enum"]
    assert set(search_kinds) == set(available_kinds(registry, "workspace.search", personal))
    assert "evidence" not in search_kinds

    # Server-side resolve_facade_call enforces underlying scope_requires & SCOPE_KEYS ban.
    with pytest.raises(DomainError) as scope_err:
        resolve_facade_call(
            registry, personal, "workspace.inspect", {"kind": "build", "params": {}}
        )
    assert scope_err.value.code == "FORBIDDEN_SCOPE"
    assert scope_err.value.detail["reason_key"] == "tool_scope_required"

    with pytest.raises(DomainError) as auth_err:
        resolve_facade_call(
            registry,
            project,
            "workspace.inspect",
            {"kind": "build", "params": {"tenant_id": str(uuid4())}},
        )
    assert auth_err.value.code == "FORBIDDEN_SCOPE"

    with pytest.raises(DomainError) as unknown_err:
        resolve_facade_call(registry, project, "workspace.inspect", {"kind": "bogus"})
    assert unknown_err.value.code == "VALIDATION_FAILED"
    assert unknown_err.value.detail["reason_key"] == "unknown_facade_kind"

    from pdos_next.agent.domain_bindings.domain_reads import SCHEMAS as DOMAIN_READ_SCHEMAS
    from pdos_next.agent.domain_bindings.m3_object_reads import SCHEMAS as M3_READ_SCHEMAS
    from pdos_next.agent.domain_bindings.project_work_reads import SCHEMAS as PROJECT_WORK_SCHEMAS
    from pdos_next.agent.memory.recall import MemorySearchInput
    from pdos_next.agent.research.tools import SearchInput as ResearchSearchInput

    target_spec, inner = resolve_facade_call(
        registry,
        project,
        "workspace.search",
        {"kind": "evidence", "query": "噪声", "limit": 5},
    )
    assert target_spec.name == "evidence.search"
    assert inner == {"query": "噪声"}
    assert DOMAIN_READ_SCHEMAS["evidence.search"].model_validate(inner).query == "噪声"

    # Memory and web search normalize top-level limit to their actual StrictModel fields.
    _, mem_inner = resolve_facade_call(
        registry, project, "workspace.search", {"kind": "memory", "query": "气密", "limit": 8}
    )
    assert MemorySearchInput.model_validate(mem_inner).page_size == 8

    _, web_inner = resolve_facade_call(
        registry, project, "workspace.search", {"kind": "web", "query": "SUP pump", "limit": 6}
    )
    assert ResearchSearchInput.model_validate(web_inner).max_results == 6

    # Inspect aliases (limit -> page_size, status -> state, query -> name_query) pass StrictModel.
    _, task_inner = resolve_facade_call(
        registry,
        project,
        "workspace.inspect",
        {"kind": "work_task", "params": {"status": "in_progress", "limit": 5}},
    )
    parsed_task = PROJECT_WORK_SCHEMAS["work.task.read"].model_validate(task_inner)
    assert parsed_task.state == "in_progress" and parsed_task.page_size == 5

    _, sup_inner = resolve_facade_call(
        registry,
        project,
        "workspace.inspect",
        {"kind": "supply_commitment", "params": {"limit": 5}},
    )
    assert PROJECT_WORK_SCHEMAS["supply.commitment.read"].model_validate(sup_inner).build_id is None

    _, cat_inner = resolve_facade_call(
        registry,
        personal,
        "workspace.inspect",
        {"kind": "categories", "params": {"query": "充气泵"}},
    )
    assert M3_READ_SCHEMAS["category.list"].model_validate(cat_inner).name_query == "充气泵"

    # Derivative proposal runs (proposal_id bound, product_id None) can inspect product_baseline.
    proposal_scope = RunScope(
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        run_id=uuid4(),
        session_id=uuid4(),
        category_id=uuid4(),
        proposal_id=uuid4(),
    )
    assert "product_baseline" in available_kinds(registry, "workspace.inspect", proposal_scope)

    # conversation_acl parity: facade calls produce the EXACT SAME dependencies as direct tools.
    fake_run = SimpleNamespace(id=uuid4(), read_sources=[])
    build_id = str(uuid4())
    proj_id = str(uuid4())
    build_result = {
        "project_id": proj_id,
        "items": [{"id": build_id, "revision": 2, "project_id": proj_id}],
    }
    assert collect_call(
        "workspace.inspect", {"kind": "build", "params": {}}, build_result, fake_run
    ) == collect_call("build.read", {}, build_result, fake_run)

    artifact_id = str(uuid4())
    ev_result = {"items": [{"artifact_id": artifact_id, "revision": 1}]}
    assert collect_call(
        "workspace.search", {"kind": "evidence", "query": "test"}, ev_result, fake_run
    ) == collect_call("evidence.search", {"query": "test"}, ev_result, fake_run)

    # CURRENT_ONLY reads (e.g. my_work) remain unverified through facade; unknown kind fails closed.
    _, _, my_work_unverified = collect_call(
        "workspace.inspect", {"kind": "my_work", "params": {}}, {"items": []}, fake_run
    )
    assert my_work_unverified is True
    _, _, bogus_unverified = collect_call(
        "workspace.inspect", {"kind": "unknown_kind"}, {"items": []}, fake_run
    )
    assert bogus_unverified is True
    assert set(SEARCH_KINDS) == {"evidence", "memory", "enterprise", "web"}

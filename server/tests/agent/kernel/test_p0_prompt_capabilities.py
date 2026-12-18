"""P0-3 (P204): declarative PromptCapabilities and concise Chinese prompt 2.0.0-p0-draft."""

import json
from types import SimpleNamespace

import pytest

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog as DomainSkillCatalog
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel import wire_layout
from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.prompts import (
    DATED_PROMPT_VERSIONS,
    GROUNDED_REPLY_VERSION,
    HISTORY_RECALL_VERSION,
    NATIVE_OUTPUT_VERSION,
    NATIVE_OUTPUT_VERSIONS,
    RECALL_VERSIONS,
    TEXT_FIRST_REPLY_VERSION,
    ZH_VERSION,
    Prompt,
    PromptCapabilities,
    PromptCatalog,
    capabilities,
    dated,
    history_contract,
)
from pdos_next.agent.kernel.skills import SkillCatalog
from pdos_next.agent.memory import candidates, constraints
from pdos_next.core.service import digest

EXPECTED_CAPABILITIES = {
    "1.0.0": PromptCapabilities(),
    "1.1.0": PromptCapabilities(memory_candidates=True),
    "1.2.0-layout-draft": PromptCapabilities(
        wire_layout_v2=True,
        memory_candidates=True,
    ),
    "1.3.0-turn-times-draft": PromptCapabilities(
        dated_history=True,
        wire_layout_v2=True,
        memory_candidates=True,
    ),
    HISTORY_RECALL_VERSION: PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        memory_candidates=True,
    ),
    "1.4.0-plain-answers-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        memory_candidates=True,
    ),
    "1.4.1-plain-answers-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        memory_candidates=True,
    ),
    "1.4.2-plain-answers-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        memory_candidates=True,
    ),
    "1.4.3-plain-answers-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        memory_candidates=True,
    ),
    NATIVE_OUTPUT_VERSION: PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        memory_candidates=True,
    ),
    GROUNDED_REPLY_VERSION: PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        stream_assistant_text=True,
        memory_candidates=True,
    ),
    ZH_VERSION: PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
    ),
    TEXT_FIRST_REPLY_VERSION: PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        text_first_reply=True,
        stream_assistant_text=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
        paraphrase_constraints=False,
    ),
    "2.0.1-p0-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        text_first_reply=True,
        stream_assistant_text=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
        paraphrase_constraints=False,
    ),
    "2.0.2-p0-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        text_first_reply=True,
        stream_assistant_text=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
        paraphrase_constraints=False,
    ),
    "2.1.0-h1-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        text_first_reply=True,
        stream_assistant_text=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
        paraphrase_constraints=False,
        facade_primitives=True,
    ),
    "2.1.1-h2-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        text_first_reply=True,
        stream_assistant_text=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
        paraphrase_constraints=False,
        facade_primitives=True,
    ),
    "2.1.4-skill-first-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        text_first_reply=True,
        stream_assistant_text=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
        paraphrase_constraints=False,
        facade_primitives=True,
    ),
    "2.1.3-letters-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        text_first_reply=True,
        stream_assistant_text=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
        paraphrase_constraints=False,
        facade_primitives=True,
    ),
    "2.1.2-steer-draft": PromptCapabilities(
        dated_history=True,
        history_recall=True,
        wire_layout_v2=True,
        native_output=True,
        grounded_reply=True,
        text_first_reply=True,
        stream_assistant_text=True,
        zh_directory=True,
        typed_evidence=True,
        memory_candidates=True,
        paraphrase_constraints=False,
        facade_primitives=True,
        during_run_message=True,
    ),
}


def test_capabilities_exact_parity_across_all_registered_versions():
    catalog = PromptCatalog()
    registered = {entry["version"] for entry in catalog.versions()}
    assert registered == set(EXPECTED_CAPABILITIES)

    for version, expected in EXPECTED_CAPABILITIES.items():
        resolved = capabilities(version)
        assert resolved == expected, version
        prompt = catalog.version(version)
        assert prompt.capabilities == expected, version
        assert dated(version) is expected.dated_history
        assert wire_layout.enabled(version) is expected.wire_layout_v2
        if version not in {
            "2.0.1-p0-draft", "2.0.2-p0-draft", "2.1.0-h1-draft", "2.1.1-h2-draft",
            "2.1.2-steer-draft", "2.1.3-letters-draft", "2.1.4-skill-first-draft",
        }:
            assert (version in DATED_PROMPT_VERSIONS) is expected.dated_history
            assert (version in RECALL_VERSIONS) is expected.history_recall
            assert (version in wire_layout.LAYOUT_PROMPT_VERSIONS) is expected.wire_layout_v2
            assert (version in NATIVE_OUTPUT_VERSIONS) is expected.native_output
            assert (
                version in candidates.MEMORY_CANDIDATE_PROMPT_VERSIONS
            ) is expected.memory_candidates
        assert (
            version in constraints.PARAPHRASE_PROMPT_VERSIONS
        ) is expected.paraphrase_constraints
        assert history_contract(version) == (
            expected.dated_history,
            expected.history_recall,
            expected.native_output,
            expected.zh_directory,
            expected.grounded_reply,
            expected.text_first_reply,
        )

    assert capabilities(None) == PromptCapabilities()
    assert capabilities("") == PromptCapabilities()
    assert capabilities("9.9.9-unknown") == PromptCapabilities()


def test_prompt_positional_constructor_populates_capabilities():
    content = "Synthetic prompt body.\n"
    prompt = Prompt("xiaopai.main", TEXT_FIRST_REPLY_VERSION, content, digest(content), "draft")
    assert prompt.capabilities == EXPECTED_CAPABILITIES[TEXT_FIRST_REPLY_VERSION]


def _write_custom_registry(tmp_path, *, capabilities_value, include_capabilities=True):
    root = tmp_path / "prompts"
    versions_dir = root / "versions"
    versions_dir.mkdir(parents=True)
    content = "Synthetic custom prompt.\n"
    (versions_dir / "9.9.9-custom.md").write_text(content)
    entry = {
        "version": "9.9.9-custom",
        "file": "versions/9.9.9-custom.md",
        "digest": digest(content),
        "status": "active",
        "created_at": "2026-11-25",
    }
    if include_capabilities:
        entry["capabilities"] = capabilities_value
    data = {
        "schema": "xiaopai-prompt-registry/v1",
        "key": "xiaopai.main",
        "active": "9.9.9-custom",
        "versions": [entry],
        "history": [],
    }
    (root / "registry.json").write_text(json.dumps(data))
    return root


def test_prompt_catalog_loads_declared_capabilities_from_custom_registry(tmp_path):
    root = _write_custom_registry(
        tmp_path,
        capabilities_value={"zh_directory": True, "typed_evidence": True},
    )
    catalog = PromptCatalog(root)
    prompt = catalog.active
    assert prompt.capabilities == PromptCapabilities(zh_directory=True, typed_evidence=True)
    system, _ = prompt.compose([{"key": "synthetic", "purpose": "Only"}])
    assert "\n技能目录\n" in system
    fake_catalog = SimpleNamespace(evidence_types={"extract": "ExtractSchema"})
    assert prompt.evidence_type(fake_catalog, "extract") == "ExtractSchema"


@pytest.mark.parametrize(
    "bad_capabilities",
    [
        "not-a-dict",
        ["zh_directory"],
        None,
        {"unknown_capability": True},
        {"zh_directory": 1},
        {"zh_directory": 0},
        {"zh_directory": "true"},
        {"zh_directory": None},
    ],
)
def test_prompt_catalog_rejects_invalid_capabilities(tmp_path, bad_capabilities):
    root = _write_custom_registry(tmp_path, capabilities_value=bad_capabilities)
    with pytest.raises(ValueError, match="Invalid prompt capabilities"):
        PromptCatalog(root)


def test_p0_draft_token_budget_capabilities_and_active_guard():
    catalog = PromptCatalog()
    assert catalog.active_version == "2.1.4-skill-first-draft"

    baseline = catalog.version(GROUNDED_REPLY_VERSION)
    draft = catalog.version(TEXT_FIRST_REPLY_VERSION)
    active = catalog.active
    assert baseline.status == "published"
    assert draft.status == "draft"
    assert active.status == "active"

    baseline_tokens = estimate_tokens(baseline.content)
    draft_tokens = estimate_tokens(draft.content)
    active_tokens = estimate_tokens(active.content)
    assert draft_tokens < 2000 and active_tokens < 2000
    assert draft_tokens < baseline_tokens * 0.45
    assert active_tokens < baseline_tokens * 0.55

    assert draft.capabilities.zh_directory is True
    assert draft.capabilities.typed_evidence is True
    assert draft.capabilities.text_first_reply is True
    assert draft.capabilities.stream_assistant_text is True
    assert draft.capabilities.wire_layout_v2 is True
    assert draft.capabilities.native_output is True
    assert draft.capabilities.grounded_reply is True
    assert draft.capabilities.memory_candidates is True
    assert draft.capabilities.paraphrase_constraints is False

    system, _ = draft.compose([{"key": "synthetic", "purpose": "Synthetic"}])
    assert "\n技能目录\n" in system

    messages = [
        {
            "role": "user",
            "content": json.dumps(
                {"goal": "测试", "context": {"category": {"id": "c1"}, "extra": 1}},
                ensure_ascii=False,
            ),
        },
        {"role": "user", "content": "# skill body"},
    ]
    sent, opening = wire_layout.arranged(
        messages, version=TEXT_FIRST_REPLY_VERSION, isolation="main"
    )
    assert opening == 1
    assert sent[0]["cache_boundary"] == "skills"
    assert json.loads(sent[1]["content"])["type"] == "run_context"
    assert sent[2]["cache_boundary"] == "envelope"
    assert wire_layout.OPENING_REPLY not in json.dumps(sent, ensure_ascii=False)


def test_skill_catalog_and_kernel_build_cleanly_for_p0_draft():
    catalog = SkillCatalog(prompt_version=TEXT_FIRST_REPLY_VERSION)
    assert len(catalog.index) == 21

    conv_props = catalog.contexts["$defs"]["conversation"]["properties"]
    turn_props = catalog.contexts["$defs"]["memory_turn"]["properties"]
    for prop in (
        "as_of",
        "older_turns",
        "total_turns",
        "included_turns",
        "omitted_earlier_turns",
        "paging_hint",
    ):
        assert prop in conv_props
    for prop in ("completed_at", "earlier_match"):
        assert prop in turn_props

    # zh_directory rewrites legacy reply prose to Chinese 正文 while keeping native reply blocks.
    assert all("reply 第一句" not in catalog.configuration(item["key"]).content
               for item in catalog.index)

    domain_catalog = DomainSkillCatalog(prompt_version=TEXT_FIRST_REPLY_VERSION)
    draft = PromptCatalog().version(TEXT_FIRST_REPLY_VERSION)
    baseline = PromptCatalog().version(GROUNDED_REPLY_VERSION)
    assert draft.evidence_type(domain_catalog, "assistant_extract") is not None
    assert draft.evidence_type(domain_catalog, "assistant_compare") is not None
    assert baseline.evidence_type(domain_catalog, "assistant_extract") is None

    kernel = AgentKernel(None, default_registry(), prompt=draft)
    assert kernel.prompt.version == TEXT_FIRST_REPLY_VERSION
    assert "\n技能目录\n" in kernel.system


def test_memory_consumers_follow_declarative_capabilities(monkeypatch):
    run_100 = SimpleNamespace(
        id="r1",
        trigger="conversation",
        versions={"prompt_identities": {"main": {"version": "1.0.0"}}},
    )
    run_200 = SimpleNamespace(
        id="r2",
        trigger="conversation",
        versions={"prompt_identities": {"main": {"version": TEXT_FIRST_REPLY_VERSION}}},
    )
    proposal = {"basis_run_id": "r1", "trigger": "按上次那样", "text": "只看欧标"}

    assert constraints.admissible(
        run_100, [proposal], {"r1": "按上次那样"}, set(), page_material=[]
    ) == (
        [],
        [{"reason": "paraphrase_prompt_not_released"}],
    )
    assert constraints.admissible(
        run_200, [proposal], {"r1": "按上次那样"}, set(), page_material=[]
    ) == (
        [],
        [{"reason": "paraphrase_prompt_not_released"}],
    )

    monkeypatch.setattr(
        constraints,
        "capabilities",
        lambda version: PromptCapabilities(paraphrase_constraints=(version == "3.0.0-draft")),
    )
    run_300 = SimpleNamespace(
        id="r3",
        trigger="conversation",
        versions={"prompt_identities": {"main": {"version": "3.0.0-draft"}}},
    )
    accepted, rejected = constraints.admissible(
        run_300, [proposal], {"r1": "按上次那样"}, set(), page_material=[]
    )
    assert len(accepted) == 1 and rejected == []

    # candidates.admit gates on capabilities(version).memory_candidates
    monkeypatch.setattr(candidates, "_mark_void", lambda *_args, **_kwargs: False)
    assert candidates.admit(None, run_100, [{"origin": "explicit"}], {}, page_material=[]) == [
        {"reason": "memory_candidate_prompt_not_released", "kind": "memory_candidate"}
    ]

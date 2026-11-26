import hashlib
import json
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.governance.prompt_admin import (
    activate,
    assert_evaluation_current,
    create_draft,
    register_draft,
    rollback,
)
from pdos_next.agent.kernel.prompts import PromptCatalog

PACKAGE = Path(__file__).resolve().parents[3] / "pdos_next/agent/prompt_packages"


def package(tmp_path):
    target = tmp_path / "prompts"
    shutil.copytree(PACKAGE, target)
    return target


def report(directory, candidate, status="passed"):
    current = PromptCatalog(directory).active
    index = SkillCatalog().index
    _, baseline_identity = current.compose(index)
    _, candidate_identity = candidate.compose(index)
    return {
        "schema": "xiaopai-prompt-ab/v1",
        "control_status": status,
        "quality_status": "not_scored",
        "baseline": {
            "key": current.key,
            "version": current.version,
            "content_digest": current.digest,
            **baseline_identity,
        },
        "candidate": {
            "version": candidate.version,
            "content_digest": candidate.digest,
            **candidate_identity,
        },
        "inputs": {"source_sha256": {"synthetic.py": "0" * 64}},
    }


def recorded(directory):
    """The history the package already carries; the tests add to a copy of the real one."""
    return len(json.loads((directory / "registry.json").read_text())["history"])


def activate_report(directory, candidate, value):
    return activate(
        directory, candidate.version, expected_active=PromptCatalog(directory).active_version,
        evaluation=value, reviewer="Synthetic Reviewer",
        current_sources=value["inputs"]["source_sha256"],
    )


def test_draft_activation_and_rollback_preserve_content_and_history(tmp_path):
    directory = package(tmp_path)
    before = recorded(directory)
    original = PromptCatalog(directory).active
    draft = create_draft(directory, "1.0.1-draft", source=original.version)
    path = directory / "versions/1.0.1-draft.md"
    path.write_text(draft.content + "Synthetic reviewed improvement.\n")
    candidate = register_draft(directory, draft.version)
    with pytest.raises(ValueError, match="Active prompt changed"):
        activate(directory, candidate.version, expected_active="9.9.9",
                 evaluation=report(directory, candidate), reviewer="Synthetic Reviewer",
                 current_sources={})
    with pytest.raises(ValueError, match="passing evaluation"):
        activate_report(directory, candidate, report(directory, candidate, "failed"))
    activated = activate_report(directory, candidate, report(directory, candidate))
    assert activated.content == candidate.content
    with pytest.raises(ValueError, match="Only an editable draft"):
        register_draft(directory, candidate.version)
    restored = rollback(
        directory, original.version, expected_active=candidate.version,
        reviewer="Synthetic Reviewer", reason="Synthetic rollback verification",
    )
    assert restored.content == original.content
    data = json.loads((directory / "registry.json").read_text())
    assert [item["kind"] for item in data["history"][before:]] == ["activate", "rollback"]
    assert data["history"][before]["quality_status"] == "not_scored"
    # Only the two versions this test moved; the package may hold other registered drafts.
    assert {item["version"]: item["status"] for item in data["versions"]
            if item["version"] in {original.version, candidate.version}} == {
        original.version: "active", candidate.version: "published"}


@pytest.mark.parametrize("version", ["../../escaped", "not semver", "/tmp/escaped"])
def test_invalid_draft_version_has_no_filesystem_or_registry_side_effect(tmp_path, version):
    directory = package(tmp_path)
    before = (directory / "registry.json").read_bytes()
    with pytest.raises(ValueError, match="Invalid prompt version"):
        create_draft(directory, version, source="1.0.0")
    assert (directory / "registry.json").read_bytes() == before
    assert not (tmp_path / "escaped.md").exists()


def test_existing_orphan_draft_is_never_deleted_by_failed_creation(tmp_path):
    directory = package(tmp_path)
    orphan = directory / "versions/1.0.1-draft.md"
    orphan.write_text("Unregistered edits that must survive.\n")
    before = (directory / "registry.json").read_bytes()
    with pytest.raises(FileExistsError):
        create_draft(directory, "1.0.1-draft", source="1.0.0")
    assert orphan.read_text() == "Unregistered edits that must survive.\n"
    assert (directory / "registry.json").read_bytes() == before


def test_activation_binds_exact_candidate_baseline_system_and_sources(tmp_path):
    directory = package(tmp_path)
    candidate = create_draft(directory, "1.0.1-draft", source="1.0.0")
    value = report(directory, candidate)
    value["candidate"]["content_digest"] = "0" * 64
    with pytest.raises(ValueError, match="exact prompt"):
        activate_report(directory, candidate, value)
    value = report(directory, candidate)
    value["baseline"]["version"] = "0.0.1"
    with pytest.raises(ValueError, match="exact prompt"):
        activate_report(directory, candidate, value)
    value = report(directory, candidate)
    active = PromptCatalog(directory).active_version
    with pytest.raises(ValueError, match="stale"):
        activate(
            directory, candidate.version, expected_active=active, evaluation=value,
            reviewer="Synthetic Reviewer",
            current_sources={**value["inputs"]["source_sha256"], "new.py": "1" * 64},
        )
    assert PromptCatalog(directory).active.version == active


def test_tampered_candidate_cannot_be_activated_or_change_registry(tmp_path):
    directory = package(tmp_path)
    candidate = create_draft(directory, "1.0.1-draft", source="1.0.0")
    value = report(directory, candidate)
    (directory / "versions/1.0.1-draft.md").write_text(candidate.content + "Tampered.\n")
    before = (directory / "registry.json").read_bytes()
    with pytest.raises(ValueError, match="not registered"):
        activate_report(directory, candidate, value)
    assert (directory / "registry.json").read_bytes() == before


def test_tampered_rollback_target_leaves_active_and_history_unchanged(tmp_path):
    directory = package(tmp_path)
    candidate = create_draft(directory, "1.0.1-draft", source="1.0.0")
    activate_report(directory, candidate, report(directory, candidate))
    original = (directory / "versions/1.0.0.md").read_text()
    (directory / "versions/1.0.0.md").write_text(original + "Tampered rollback target.\n")
    before = (directory / "registry.json").read_bytes()
    with pytest.raises(ValueError, match="not registered"):
        rollback(directory, "1.0.0", expected_active=candidate.version,
                 reviewer="Synthetic Reviewer", reason="Synthetic tamper check")
    assert (directory / "registry.json").read_bytes() == before
    assert PromptCatalog(directory).active.version == candidate.version


def test_concurrent_activation_cannot_lose_history_or_replace_expected_active(tmp_path):
    directory = package(tmp_path)
    candidate = create_draft(directory, "1.0.1-draft", source="1.0.0")
    value = report(directory, candidate)
    before, active = recorded(directory), PromptCatalog(directory).active_version

    def attempt():
        try:
            activate(
                directory, candidate.version, expected_active=active, evaluation=value,
                reviewer="Synthetic Reviewer",
                current_sources=value["inputs"]["source_sha256"],
            )
            return True
        except ValueError:
            return False

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(lambda _: attempt(), range(2)))
    assert sorted(results) == [False, True]
    data = json.loads((directory / "registry.json").read_text())
    assert data["active"] == candidate.version and len(data["history"]) == before + 1


def test_evaluation_source_fingerprint_rejects_stale_code(tmp_path):
    source = tmp_path / "source.py"
    source.write_text("value = 1\n")
    current = hashlib.sha256(source.read_bytes()).hexdigest()
    value = {"inputs": {"source_sha256": {"source.py": current}}}
    assert_evaluation_current(value, tmp_path)
    assert_evaluation_current(value, current_hashes=value["inputs"]["source_sha256"])
    source.write_text("value = 2\n")
    with pytest.raises(ValueError, match="stale"):
        assert_evaluation_current(value, tmp_path)
    with pytest.raises(ValueError, match="stale"):
        assert_evaluation_current(value, current_hashes={})
    with pytest.raises(ValueError, match="stale"):
        assert_evaluation_current(
            {"inputs": {"source_sha256": {"../outside.py": current}}}, tmp_path,
        )


def real_comparison(current, candidate, verdict="candidate_better", **changes):
    """The parts of an ``xiaopai_prompt_ab.py`` ab.json that activation reads (P195)."""
    def arm(prompt):
        return {"identity": {"prompt_version": prompt.version, "prompt_digest": prompt.digest,
                             "system_digest": "0" * 64, "model": "synthetic-model"}}

    return {"schema": "xiaopai-prompt-ab-real/v1", "quality_status": "rule_scored",
            "complete": True, "baseline": "A", "arms": {"A": arm(current), "B": arm(candidate)},
            "comparisons": {"B": {"verdict": verdict}}, **changes}


def test_activation_records_a_real_model_comparison_only_for_this_exact_change(tmp_path):
    directory = package(tmp_path)
    original = PromptCatalog(directory).active
    draft = create_draft(directory, "9.0.1-ab-draft", source=original.version)
    (directory / "versions/9.0.1-ab-draft.md").write_text(draft.content + "Synthetic change.\n")
    candidate = register_draft(directory, draft.version)
    value = report(directory, candidate)
    registry = (directory / "registry.json").read_text()

    def attempt(quality):
        return activate(
            directory, candidate.version, expected_active=original.version, evaluation=value,
            reviewer="Synthetic Reviewer", current_sources=value["inputs"]["source_sha256"],
            quality=quality)

    for refused, reason in (
        (real_comparison(original, candidate, "candidate_worse"), "found the candidate worse"),
        (real_comparison(original, candidate, quality_status="incomplete"), "complete"),
        (real_comparison(original, candidate, complete=False), "complete"),
        (real_comparison(candidate, candidate), "baseline is not the active prompt"),
        (real_comparison(original, draft), "did not run this candidate"),
        (real_comparison(original, candidate, comparisons={}), "no verdict"),
        ({**value, "quality_status": "rule_scored"}, "complete"),
    ):
        with pytest.raises(ValueError, match=reason):
            attempt(refused)
        assert (directory / "registry.json").read_text() == registry
    quality = real_comparison(original, candidate, "no_consistent_difference")
    attempt(quality)
    entry = json.loads((directory / "registry.json").read_text())["history"][-1]
    assert entry["version"] == candidate.version
    assert entry["quality_status"] == "rule_scored"
    assert entry["quality_verdict"] == "no_consistent_difference"
    assert entry["quality_evaluation_digest"] == hashlib.sha256(json.dumps(
        quality, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    assert len(entry["evaluation_digest"]) == 64


def test_activation_without_a_real_model_comparison_records_what_it_did_before(tmp_path):
    directory = package(tmp_path)
    draft = create_draft(directory, "9.0.2-ab-draft",
                         source=PromptCatalog(directory).active_version)
    candidate = register_draft(directory, draft.version)
    activate_report(directory, candidate, report(directory, candidate))
    entry = json.loads((directory / "registry.json").read_text())["history"][-1]
    assert entry["quality_status"] == "not_scored"
    assert not {"quality_verdict", "quality_evaluation_digest"} & set(entry)


def test_create_and_register_draft_preserve_declared_capabilities(tmp_path):
    from pdos_next.agent.kernel.prompts import TEXT_FIRST_REPLY_VERSION

    directory = package(tmp_path)
    source = PromptCatalog(directory).version(TEXT_FIRST_REPLY_VERSION)
    draft = create_draft(directory, "2.0.99-test-draft", source=TEXT_FIRST_REPLY_VERSION)
    assert draft.capabilities == source.capabilities
    path = directory / "versions/2.0.99-test-draft.md"
    path.write_text(draft.content + "补充一句。\n")
    registered = register_draft(directory, draft.version)
    assert registered.capabilities == source.capabilities
    entry = next(
        item
        for item in json.loads((directory / "registry.json").read_text())["versions"]
        if item["version"] == "2.0.99-test-draft"
    )
    assert entry["capabilities"]["text_first_reply"] is True
    assert entry["capabilities"]["zh_directory"] is True


def semantic_comparison(current, candidate, quality, verdict="candidate_better", **changes):
    """The parts of ``xiaopai_prompt_judge.py`` semantic.json that activation reads (P1-3b)."""
    def arm(prompt):
        return {"identity": {"prompt_version": prompt.version, "prompt_digest": prompt.digest,
                             "system_digest": "0" * 64, "model": "synthetic-model"}}

    ab_digest = hashlib.sha256(json.dumps(
        quality, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    return {
        "schema": "xiaopai-prompt-ab-semantic/v1",
        "quality_status": "semantic_scored",
        "complete": True,
        "judge_model": "synthetic-judge-v1",
        "ab_evaluation_digest": ab_digest,
        "rubric": {"version": "1.0.0", "sha256": "f" * 64, "trusted_root": False},
        "baseline": "A",
        "arms": {"A": arm(current), "B": arm(candidate)},
        "comparisons": {"B": {"verdict": verdict}},
        **changes,
    }


def test_activation_enforces_bound_semantic_evaluation_and_records_status(tmp_path):
    directory = package(tmp_path)
    original = PromptCatalog(directory).active
    draft = create_draft(directory, "9.0.3-sem-draft", source=original.version)
    (directory / "versions/9.0.3-sem-draft.md").write_text(draft.content + "Semantic gate check.\n")
    candidate = register_draft(directory, draft.version)
    value = report(directory, candidate)
    quality = real_comparison(original, candidate, "no_consistent_difference")
    registry = (directory / "registry.json").read_text()

    def attempt(*, q=quality, s=None):
        return activate(
            directory, candidate.version, expected_active=original.version, evaluation=value,
            reviewer="Synthetic Reviewer", current_sources=value["inputs"]["source_sha256"],
            quality=q, semantic=s)

    valid_sem = semantic_comparison(original, candidate, quality, "candidate_better")
    with pytest.raises(ValueError, match="matching rule-scored"):
        attempt(q=None, s=valid_sem)
    assert (directory / "registry.json").read_text() == registry

    for refused, reason in (
        (
            semantic_comparison(original, candidate, quality, "candidate_worse"),
            "found the candidate worse",
        ),
        (
            semantic_comparison(original, candidate, quality, quality_status="incomplete"),
            "complete",
        ),
        (semantic_comparison(original, candidate, quality, complete=False), "complete"),
        (
            semantic_comparison(original, candidate, quality, ab_evaluation_digest="1" * 64),
            "does not match",
        ),
        (semantic_comparison(original, candidate, quality, judge_model=""), "judge model"),
        (semantic_comparison(candidate, candidate, quality), "baseline is not the active prompt"),
        (semantic_comparison(original, draft, quality), "did not score this candidate"),
    ):
        with pytest.raises(ValueError, match=reason):
            attempt(s=refused)
        assert (directory / "registry.json").read_text() == registry

    attempt(s=valid_sem)
    entry = json.loads((directory / "registry.json").read_text())["history"][-1]
    assert entry["version"] == candidate.version
    assert entry["quality_status"] == "rule_and_semantic_scored"
    assert entry["quality_verdict"] == "no_consistent_difference"
    assert entry["semantic_verdict"] == "candidate_better"
    assert entry["semantic_judge_model"] == "synthetic-judge-v1"
    assert entry["semantic_rubric_digest"] == "f" * 64
    assert len(entry["semantic_evaluation_digest"]) == 64

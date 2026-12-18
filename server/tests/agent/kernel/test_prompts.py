import json
import shutil
from pathlib import Path

import pytest

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.governance.prompt_admin import create_draft, diff, register_draft
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.prompts import PromptCatalog

PACKAGE = Path(__file__).resolve().parents[3] / "pdos_next/agent/prompt_packages"


def copy_package(tmp_path):
    target = tmp_path / "prompts"
    shutil.copytree(PACKAGE, target)
    return target


def test_active_prompt_is_independent_code_and_composes_the_same_skill_directory():
    catalog = PromptCatalog()
    active = catalog.active
    system, identity = active.compose([{"key": "synthetic", "purpose": "Synthetic only"}])
    # Pinned on purpose: activating another version has to show up in review here.
    assert active.key == "xiaopai.main" and active.version == "2.1.4-skill-first-draft"
    assert catalog.version("1.4.3-plain-answers-draft").status == "published"
    assert catalog.version("1.5.1-grounded-reply-draft").status == "published"
    assert catalog.version("1.5.0-native-output-draft").status == "draft"
    assert active.content.startswith("你是 PDOS 的小Pai")
    expected_directory = '[{"key": "synthetic", "purpose": "Synthetic only"}]'
    assert system == active.content + "\n技能目录\n" + expected_directory
    assert identity == {
        "key": active.key,
        "version": active.version,
        "content_digest": active.digest,
        "system_digest": identity["system_digest"],
    }
    assert len(identity["system_digest"]) == 64


def test_unregistered_draft_does_not_break_or_change_the_active_prompt(tmp_path):
    package = copy_package(tmp_path)
    original = PromptCatalog(package).active
    draft = create_draft(package, "1.0.1-draft", source=original.version)
    path = package / "versions/1.0.1-draft.md"
    path.write_text(draft.content + "Synthetic draft instruction.\n")
    assert PromptCatalog(package).active.content == original.content
    with pytest.raises(ValueError, match="not registered"):
        PromptCatalog(package).version(draft.version)
    registered = register_draft(package, draft.version)
    assert registered.content.endswith("Synthetic draft instruction.\n")
    assert PromptCatalog(package).active.content == original.content
    patch = diff(package, original.version, registered.version)
    assert f"--- xiaopai.main@{original.version}" in patch
    assert "+++ xiaopai.main@1.0.1-draft" in patch
    assert "+Synthetic draft instruction." in patch


def test_kernel_can_evaluate_a_registered_version_without_changing_the_default(tmp_path):
    package = copy_package(tmp_path)
    active = PromptCatalog(package).active_version
    create_draft(package, "1.0.1-draft", source=active)
    candidate = PromptCatalog(package).version("1.0.1-draft")
    control = AgentKernel(None, default_registry())
    evaluation = AgentKernel(None, default_registry(), prompt=candidate)
    assert control.prompt.version == active
    assert evaluation.prompt.version == "1.0.1-draft"
    assert evaluation.system == control.system
    assert evaluation.prompt_identity["version"] == "1.0.1-draft"
    assert evaluation.prompt_identity["system_digest"] == control.prompt_identity["system_digest"]


def test_prompt_registry_rejects_path_escape_and_active_content_edits(tmp_path):
    package = copy_package(tmp_path)
    registry = package / "registry.json"
    data = json.loads(registry.read_text())
    data["versions"][0]["file"] = "../outside.md"
    registry.write_text(json.dumps(data))
    with pytest.raises(ValueError, match="inside the package"):
        PromptCatalog(package)

    package = copy_package(tmp_path / "second")
    active = PromptCatalog(package).active
    (package / f"versions/{active.version}.md").write_text(
        active.content + "Unregistered active edit.\n")
    with pytest.raises(ValueError, match="not registered"):
        _ = PromptCatalog(package).active

def test_history_candidate_rejects_a_worker_catalog_built_for_another_contract():
    from pdos_next.agent.kernel.prompts import HISTORY_RECALL_VERSION
    from pdos_next.errors import DomainError

    registry = default_registry()
    prompts = PromptCatalog()
    previous = AgentKernel(None, registry, prompt=prompts.version("1.1.0"))
    candidate = prompts.version(HISTORY_RECALL_VERSION)
    with pytest.raises(DomainError, match="技能上下文合同"):
        AgentKernel(None, registry, catalog=previous.catalog, prompt=candidate)
    current = AgentKernel(None, registry, prompt=candidate)
    key = "public_research"
    assert current.catalog.configuration(key).digest != previous.catalog.configuration(key).digest

"""A package override must validate before it can be bound to a Run or qualification."""

import shutil
from pathlib import Path

import pytest

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.memory import scope_assemble


def test_changed_recipe_is_bound_to_only_that_skill_and_invalid_budget_stops_the_catalog(tmp_path):
    directory = Path(scope_assemble.__file__).resolve().parents[1] / "skill_packages"
    packages = tmp_path / "packages"
    shutil.copytree(directory, packages)
    skill = packages / "work_management.md"
    baseline = SkillCatalog(packages)
    original = skill.read_text()
    skill.write_text(original.replace("budget_tokens: 560", "budget_tokens: 500", 1))
    updated = SkillCatalog(packages)
    def digests(catalog):
        return {item["key"]: catalog.configuration(item["key"]).digest for item in catalog.index}

    previous, current = digests(baseline), digests(updated)
    assert {key for key in previous if previous[key] != current[key]} == {"work_management"}
    assert scope_assemble.recipe([updated.configuration("work_management")])[
        "scope_notes"]["budget_tokens"] == 500
    skill.write_text(original.replace("budget_tokens: 560", "budget_tokens: 801", 1))
    with pytest.raises(ValueError, match="budget for scope_notes"):
        SkillCatalog(packages)

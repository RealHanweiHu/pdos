"""Work skill reaches real commands without changing identity or decision gates."""

import json
import re
from dataclasses import replace
from hashlib import sha256
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.agent.domain_bindings.command_usage import registry as usage
from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import HUMAN_ONLY, default_registry
from pdos_next.agent.kernel.disclosure import disclosed_names
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.types import RunScope
from pdos_next.core.contracts import PAYLOADS
from pdos_next.domain.quality.execution.evidence import POSITION
from pdos_next.errors import DomainError

# The retired commitment commands and named human-only actions stay outside the skill.
WORK = {
    name for name in PAYLOADS
    if name.startswith("work.")
    and name not in HUMAN_ONLY
    and name not in {"work.commitment.accept", "work.commitment.review"}
}


@pytest.fixture
def loaded():
    return SkillCatalog().load("work_management", None, lambda *_: True)


@pytest.fixture
def scope():
    return RunScope(*(uuid4() for _ in range(7)), project_id=uuid4())


def test_work_skill_uses_native_wire_and_covers_all_actual_commands(loaded):
    assert loaded.metadata["output_schema"] == AgentKernel(None, default_registry()).output_schema(
        "main"
    )
    assert {
        name for name in loaded.operations if name in PAYLOADS and name.startswith("work.")
    } == WORK
    assert "work.reference.checklist.read" in loaded.operations
    assert default_registry().get("work.reference.checklist.read").tier == "READ"
    assert WORK and all(usage()[name].written for name in WORK)


def test_work_qualification_lists_only_six_approved_plan_operations(loaded):
    from pdos_next.agent.governance.qualification_binding import draft_operations
    from pdos_next.domain.projects.npi.automatic import OPERATIONS

    registry = default_registry()
    assert draft_operations(loaded, registry) == sorted(OPERATIONS)
    assert all(registry.get(name).tier == "T0" for name in OPERATIONS)
    assert registry.get("work.stage.decide").tier == "T2-prepare-only"
    assert registry.get("work.baseline.approve").tier == "T2-prepare-only"


@pytest.mark.parametrize("name", sorted(WORK))
def test_work_commands_need_loaded_enabled_skill_and_never_enter_child(name, loaded, scope):
    registry = default_registry()
    arguments = {"project_id": str(scope.project_id)}
    for skills, enabled in (({}, True), ({loaded.key: loaded}, False)):
        with pytest.raises(DomainError):
            registry.authorize(scope, name, arguments, skills, lambda *_, value=enabled: value)
    spec = registry.authorize(scope, name, arguments, {loaded.key: loaded}, lambda *_: True)
    # Since P76 item 4b a T2 approval needs the skill too, and still only prepares.
    assert spec.operation_key == (None if spec.prepares_only else name)
    assert spec.tier in {"T0", "T1", "T2-prepare-only"}
    assert name not in disclosed_names(registry)
    assert name in disclosed_names(registry, operations=loaded.operations)
    with pytest.raises(DomainError):
        registry.authorize(
            replace(scope, isolation="extract"),
            name,
            arguments,
            {loaded.key: loaded},
            lambda *_: True,
        )
    with pytest.raises(DomainError):
        registry.authorize(
            scope,
            name,
            {**arguments, "requester_id": str(scope.requester_id)},
            {loaded.key: loaded},
            lambda *_: True,
        )


def test_work_documented_task_is_valid_domain_input_without_model_authority(loaded):
    raw = re.findall(r"```json work.task.create\n(.*?)\n```", loaded.content, re.S)
    assert len(raw) == 1
    value = json.loads(raw[0])
    payload = PAYLOADS["work.task.create"].model_validate(value)
    assert payload.outcomes[0].required and payload.sources[0].kind == "artifact"
    position = POSITION.fullmatch(payload.sources[0].position)
    assert position and position.group(1) == "1"
    assert position.group(2) == sha256("请整理噪声复验原件并交付可核对报告。".encode()).hexdigest()
    with pytest.raises(ValidationError):
        PAYLOADS["work.task.create"].model_validate({**value, "qualified": True})
    # P245: sources are optional for a new task; any given source is still checked.
    assert PAYLOADS["work.task.create"].model_validate({**value, "sources": []}).sources == ()


def test_work_group_loading_is_monotonic_and_takes_effect_on_next_model_call(loaded, scope):
    from pdos_next.agent.kernel.bindings import SkillBinding
    from pdos_next.agent.kernel.disclosure import binding_operations
    from pdos_next.agent.kernel.types import ModelTurn, ToolCall
    from tests.agent.kernel import pure_graph
    from tests.agent.kernel.test_graph import Host, final

    def load(group):
        return ToolCall(id="load-" + group, name="skill.load",
                        arguments={"name": "work_management/" + group})

    registry = default_registry()
    groups = ("plan", "delivery", "changes", "gates", "framework", "followup", "memo", "issues")
    # Attempt a T2 preparation in the same batch as the first gates load.
    decide = ToolCall(id="gate", name="work.stage.decide", arguments={})
    turns = [ModelTurn(calls=(load("missing"),))]
    for group in groups:
        turns.append(ModelTurn(calls=(load(group), decide) if group == "gates" else (load(group),)))
    turns.extend([ModelTurn(calls=(load("gates"),)), ModelTurn(calls=(decide,)), final()])
    host = Host(turns)
    kernel = AgentKernel(host, registry)
    actual = replace(scope, product_id=uuid4())
    result = pure_graph.execute(kernel, actual, goal="项目工作办理", preload=[loaded.key])
    # D792: the run discloses the workspace.inspect/search facades, not the reads behind them.
    current = set(disclosed_names(registry, scope=actual, facade_primitives=True)) | {
        "work.reference.checklist.read", "work.task.create", "work.status_update.create",
    }
    visible = [{item["name"] for item in tools} for _, tools in host.prefixes]
    assert visible[0] == visible[1] == current
    # P278 reserves stage condition closure and waiver for the named owner.
    # D998 (P284): work.plan.propose left the plan group (the person proposes on the page).
    # P287: team memos (scope_note.save / retire) joined as the memo group.
    # P292: the issues group adds work.issue.record and work.issue.withdraw.
    assert len(loaded.group_by_tool) == 24 and set(loaded.group_by_tool.values()) == set(groups)
    for index, group in enumerate(groups, start=2):
        current.update(name for name, owner in loaded.group_by_tool.items() if owner == group)
        assert visible[index] == current
    assert visible[-2] == visible[-1] == set(disclosed_names(
        registry, operations=loaded.operations, scope=actual, facade_primitives=True))
    assert [item[0] for item in host.prepared] == ["work.stage.decide"] and not host.writes
    errors = [r["value"]["error"]["code"] for r in result["tool_results"] if "error" in r["value"]]
    assert errors == ["VALIDATION_FAILED", "FORBIDDEN_SCOPE"]
    binding = SkillBinding.model_validate(result["loaded"][0])
    assert binding_operations(kernel.catalog, [binding]) == loaded.operations
    assert len([event for event in host.events if event["type"] == "skill_loaded"]) == 1


def test_change_completion_skill_retains_named_prepare_only_boundary():
    skill = SkillCatalog().configuration("change_control")
    registry = default_registry()
    assert skill.version == "0.1.9-draft"
    for name in ("change.order.void", "change.order.rescope"):
        assert name in HUMAN_ONLY and name not in skill.operations
        assert name not in {spec.name for spec in registry.specs(include_human_only=False)}
    assert registry.get("change.effectivity.record").tier == "T1"
    assert usage()["change.effectivity.record"].written
    for name in ("change.verification.record", "change.close"):
        assert name in skill.operations
        assert usage()[name].written
        spec = registry.get(name)
        # P241 moved both to the simplified set: a T1 card the person confirms, never an
        # AI write.
        assert spec.tier == "T1" and not spec.prepare_only and spec.operation_key == name

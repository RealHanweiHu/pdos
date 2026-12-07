"""D790 (P219): Subtask Profile Registry & Compute Sandbox (CPK, Tolerance, What-If)."""

import importlib.util
import json
import subprocess
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.agent.domain_bindings.primitive_facades import available_kinds
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.graph import Budget
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.session.conversation_acl import EVIDENCE, READ_TOOLS
from pdos_next.agent.subtasks.analysis_sandbox import OPERATIONS, _expected, analyze_sealed
from pdos_next.agent.subtasks.profile_registry import (
    SubtaskProfileRegistry,
    SubtaskProfileSpec,
    default_profile_registry,
)
from pdos_next.agent.subtasks.profiles import PAGE_READERS, isolations

WORKER_PATH = (
    Path(__file__).resolve().parents[4] / "containers" / "analysis-sandbox" / "worker.py"
)


def _load_worker():
    spec = importlib.util.spec_from_file_location("analysis_sandbox_worker", WORKER_PATH)
    module = importlib.util.module_from_spec(spec)
    assert spec and spec.loader
    spec.loader.exec_module(module)
    return module


def test_subtask_profile_registry_unifies_readers_tiers_budgets_and_result_types():
    reg = default_profile_registry()
    assert set(reg.names()) == {
        "research",
        "extract",
        "mcp",
        "assistant_extract",
        "assistant_compare",
        "critic",
    }
    assert PAGE_READERS == reg.page_readers()
    assert PAGE_READERS == {
        "research": "research.read",
        "extract": "evidence.artifact.read",
        "mcp": "mcp.result.read",
        "assistant_extract": "assistant.passage.read",
        "assistant_compare": "assistant.comparison.read",
    }
    assert isolations("research.search") == frozenset({"main", "research"})
    assert isolations("evidence.artifact.read") == frozenset({"extract"})
    assert "critic" in isolations("result.read")
    assert reg.get("critic").default_tier == "reasoning"
    assert reg.get("critic").page_reader is None
    assert reg.get("mcp").default_tier == "fast"
    assert all(not reg.get(name).write_tools_allowed for name in reg.names())


def test_subtask_profile_registry_rejects_writes_duplicates_and_main():
    with pytest.raises(ValueError, match="read-only"):
        SubtaskProfileSpec(
            name="bad",
            page_reader=None,
            default_tier="fast",
            default_budget=Budget(),
            result_type="x",
            write_tools_allowed=True,
        )
    with pytest.raises(ValueError, match="main"):
        SubtaskProfileSpec(
            name="main",
            page_reader=None,
            default_tier="fast",
            default_budget=Budget(),
            result_type="x",
        )
    custom = SubtaskProfileRegistry()
    calls = []

    def shared_binder(registrar):
        calls.append(registrar)

    custom.register(
        SubtaskProfileSpec(
            name="p1",
            page_reader="p1.read",
            default_tier="standard",
            default_budget=Budget(),
            result_type="r1",
            binder=shared_binder,
        )
    )
    custom.register(
        SubtaskProfileSpec(
            name="p2",
            page_reader="p2.read",
            default_tier="fast",
            default_budget=Budget(),
            result_type="r2",
            binder=shared_binder,
        )
    )
    with pytest.raises(ValueError, match="Duplicate"):
        custom.register(
            SubtaskProfileSpec(
                name="p1",
                page_reader=None,
                default_tier="fast",
                default_budget=Budget(),
                result_type="r1",
            )
        )
    custom.register_all_bindings("REGISTRAR")
    assert calls == ["REGISTRAR"]


def test_compute_sandbox_cpk_tolerance_and_what_if_host_verified(monkeypatch):
    worker = _load_worker()
    image = "sha256:" + "a" * 64

    def fake_docker(command, *, input, **_kwargs):
        assert command[-1] == image
        assert {
            "--network=none",
            "--read-only",
            "--cap-drop=ALL",
            "--user=65532:65532",
            "--security-opt=no-new-privileges",
            "--pull=never",
        } <= set(command)
        assert all(not item.startswith(("--env", "--volume", "--mount")) for item in command)
        out = json.dumps(worker.analyze(json.loads(input)), allow_nan=False).encode()
        return subprocess.CompletedProcess(command, 0, out)

    monkeypatch.setattr(subprocess, "run", fake_docker)

    # 1. CPK computation (values centered around 1000um, LSL=950, USL=1050)
    cpk_job = {
        "operation": "cpk.compute",
        "values": [995, 1000, 1005, 1000, 998, 1002],
        "lsl": 950,
        "usl": 1050,
    }
    cpk = analyze_sealed(cpk_job, image_id=image)
    assert cpk == _expected(OPERATIONS["cpk.compute"].model_validate(cpk_job))
    assert cpk["count"] == 6
    assert cpk["mean_x10000"] == 10_000_000
    assert cpk["out_of_spec_count"] == 0
    assert cpk["within_spec"] is True
    assert cpk["cp_x10000"] == cpk["cpk_x10000"]
    assert cpk["cpk_x10000"] > 40_000  # Cpk > 4.0

    # Zero-variance readings return cp_x10000=None, cpk_x10000=None without ZeroDivisionError.
    flat = analyze_sealed(
        {"operation": "cpk.compute", "values": [100, 100, 100], "lsl": 90, "usl": 110},
        image_id=image,
    )
    assert flat["std_sample_x10000"] == 0
    assert flat["cp_x10000"] is None
    assert flat["cpk_x10000"] is None

    # 2. Tolerance stackup (3-4-5 triangle -> RSS = 50 -> 500_000)
    tol_job = {
        "operation": "tolerance.stackup",
        "dimensions": [
            ["housing", 10000, 30, 1],
            ["pcb", 9800, 40, -1],
        ],
        "target_min": 100,
        "target_max": 300,
    }
    tol = analyze_sealed(tol_job, image_id=image)
    assert tol == _expected(OPERATIONS["tolerance.stackup"].model_validate(tol_job))
    assert tol["nominal_gap"] == 200
    assert tol["worst_case_tol"] == 70
    assert tol["worst_case_min"] == 130
    assert tol["worst_case_max"] == 270
    assert tol["rss_tol_x10000"] == 500_000
    assert tol["worst_case_in_target"] is True

    # 3. Cost & lead-time What-If simulation
    what_if_job = {
        "operation": "what_if.simulate",
        "items": [
            ["mcu", 450, 42],
            ["battery", 320, 28],
            ["enclosure", 180, 35],
        ],
        "scenarios": [
            ["alt_mcu", [["mcu", -60, -10]]],
            ["expedite_enclosure", [["enclosure", 90, -14]]],
        ],
    }
    sim = analyze_sealed(what_if_job, image_id=image)
    assert sim == _expected(OPERATIONS["what_if.simulate"].model_validate(what_if_job))
    assert sim["baseline_total_cost"] == 950
    assert sim["baseline_max_lead_days"] == 42
    by_name = {row["name"]: row for row in sim["scenarios"]}
    assert by_name["alt_mcu"] == {
        "name": "alt_mcu",
        "total_cost": 890,
        "cost_delta": -60,
        "max_lead_days": 35,
        "lead_days_delta": -7,
    }
    assert by_name["expedite_enclosure"] == {
        "name": "expedite_enclosure",
        "total_cost": 1040,
        "cost_delta": 90,
        "max_lead_days": 42,
        "lead_days_delta": 0,
    }


def test_compute_sandbox_rejects_tampering_and_invalid_inputs(monkeypatch):
    image = "sha256:" + "b" * 64

    def tampered(command, **_kwargs):
        return subprocess.CompletedProcess(
            command,
            0,
            b'{"count":2,"mean_x10000":100,"std_sample_x10000":0,"cp_x10000":999999,'
            b'"cpk_x10000":999999,"out_of_spec_count":0,"within_spec":true}',
        )

    monkeypatch.setattr(subprocess, "run", tampered)
    with pytest.raises(ValueError, match="match"):
        analyze_sealed(
            {"operation": "cpk.compute", "values": [10, 12], "lsl": 5, "usl": 15},
            image_id=image,
        )

    with pytest.raises(ValidationError):
        analyze_sealed(
            {"operation": "cpk.compute", "values": [10, 12], "lsl": 15, "usl": 15},
            image_id=image,
        )
    with pytest.raises(ValidationError):
        analyze_sealed(
            {
                "operation": "what_if.simulate",
                "items": [["a", 10, 5]],
                "scenarios": [["s1", [["unknown_part", 1, 1]]]],
            },
            image_id=image,
        )
    with pytest.raises(ValueError, match="Unsupported analysis operation"):
        analyze_sealed({"operation": "python.exec", "code": "import os"}, image_id=image)


def test_new_analysis_tools_registered_in_acl_and_artifact_gated_in_facade():
    registry = default_registry()
    new_tools = {
        "analysis.cpk.compute",
        "analysis.tolerance.stackup",
        "analysis.what_if.simulate",
    }
    assert new_tools <= EVIDENCE
    assert new_tools <= READ_TOOLS
    for name in new_tools:
        spec = registry.get(name)
        assert spec.tier == "READ"
        assert spec.taint == "external"
        assert spec.superseded_by_facade is True

    scope_no_artifacts = RunScope(
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        session_id=uuid4(),
        run_id=uuid4(),
        category_id=uuid4(),
    )
    scope_with_artifacts = RunScope(
        tenant_id=scope_no_artifacts.tenant_id,
        requester_id=scope_no_artifacts.requester_id,
        writer_id=scope_no_artifacts.writer_id,
        session_id=scope_no_artifacts.session_id,
        run_id=scope_no_artifacts.run_id,
        category_id=scope_no_artifacts.category_id,
        artifact_ids=(uuid4(),),
    )
    kinds_without = available_kinds(registry, "workspace.inspect", scope_no_artifacts)
    kinds_with = available_kinds(registry, "workspace.inspect", scope_with_artifacts)
    for kind in (
        "analysis_cpk_compute",
        "analysis_tolerance_stackup",
        "analysis_what_if_simulate",
    ):
        assert kind not in kinds_without
        assert kind in kinds_with


def test_a_mismatched_material_names_the_analysis_whose_format_it_fits():
    """D861: readings stats asked of a CPK file is told to use the CPK analysis."""
    import json
    from types import SimpleNamespace

    from pdos_next.agent.subtasks.analysis_sandbox_reads import _fitting_tools

    cpk = {"unit": "PSI", "values": [149, 150, 151, 150, 149, 151], "lsl": 145, "usl": 155}
    assert _fitting_tools([SimpleNamespace(text=json.dumps(cpk))]) == ["analysis.cpk.compute"]
    readings = {"unit": "PSI", "values": [149, 150, 151]}
    assert "analysis.readings.stats" in _fitting_tools([SimpleNamespace(text=json.dumps(readings))])
    assert _fitting_tools([SimpleNamespace(text="not json")]) == []
    assert _fitting_tools([SimpleNamespace(text="{}"), SimpleNamespace(text="{}")]) == []

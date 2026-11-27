import json
import os
import subprocess
from uuid import uuid4

import pytest
from pydantic import ValidationError
from verification.handoff.fixtures import artifact

from pdos_next.agent.domain_bindings.domain_adapter import DomainCommands
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.agent.subtasks.analysis_sandbox import analyze_sealed
from pdos_next.agent.subtasks.analysis_sandbox_reads import AnalysisReads
from pdos_next.errors import DomainError
from tests.agent.memory.support import scope, start


def test_fixed_container_and_host_verification(monkeypatch):
    image = "sha256:" + "9" * 64

    def corrupt(command, **kwargs):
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
        return subprocess.CompletedProcess(
            command, 0, b'{"count":1,"minimum":4,"maximum":4,"sum":40}'
        )

    monkeypatch.setattr(subprocess, "run", corrupt)
    with pytest.raises(ValueError, match="match"):
        analyze_sealed({"operation": "readings.stats", "values": [4]}, image_id=image)
    with pytest.raises(ValidationError):
        analyze_sealed({"operation": "readings.stats", "values": [True]}, image_id=image)
    with pytest.raises(ValueError, match="immutable"):
        analyze_sealed({"operation": "readings.stats", "values": [4]}, image_id="latest")


def test_registered_tools_recheck_real_pinned_sources(setup):
    if not os.getenv("PDOS_ANALYSIS_SANDBOX_IMAGE_ID"):
        pytest.skip("Set PDOS_ANALYSIS_SANDBOX_IMAGE_ID to the built, local image ID")
    pins = []
    for body in (
        {"unit": "ea", "rows": [["A", 2], ["B", 1], ["A", 1]]},
        {"unit": "ea", "rows": [["A", 3], ["C", 2]]},
        {"unit": "mV", "values": [-4, 2, 2, 8]},
    ):
        ref = artifact(setup, json.dumps(body))
        pins.append({k: ref[k] for k in ("artifact_id", "expected_revision")})
    run_id, _ = start(setup, sources=pins, product_id=str(setup.product))
    bound = scope(setup, run_id)
    tools = AnalysisReads(KernelStore(setup.engine), DomainCommands).handlers()
    registry = default_registry()
    assert all(
        registry.get(k).tier == "READ" and registry.get(k).taint == "external" for k in tools
    )
    bom = tools["analysis.bom.compare"](
        bound,
        dict(left_artifact_id=pins[0]["artifact_id"], right_artifact_id=pins[1]["artifact_id"]),
    )
    assert bom["differences"] == [["B", 1, 0], ["C", 0, 2]]
    assert [s["artifact_id"] for s in bom["sources"]] == [p["artifact_id"] for p in pins[:2]]
    stats = tools["analysis.readings.stats"](bound, {"artifact_id": pins[2]["artifact_id"]})
    assert {k: stats[k] for k in ("unit", "count", "minimum", "maximum", "sum")} == dict(
        unit="mV", count=4, minimum=-4, maximum=8, sum=8
    )
    with pytest.raises(DomainError, match="超出"):
        tools["analysis.readings.stats"](bound, {"artifact_id": str(uuid4())})

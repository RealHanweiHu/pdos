from copy import deepcopy

import pytest

from pdos_next.domain.projects.governance.metrics import evaluate
from pdos_next.domain.projects.governance.pilot_metrics import calculate
from pdos_next.errors import DomainError
from tests.manufacturing.trials.test_pilot_results import batch


def fixed(value):
    return {"kind": "pilot_result", "id": str(value.record.observation_id), "revision": 2,
            "run_id": str(value.fixed.pilot_id), "basis_sha256": "a" * 64,
            "rules_version": "pilot_first_pass_yield@1", "batch": value.model_dump(mode="json")}


def test_pvt_uses_first_pass_and_fixed_input_even_after_successful_rework():
    value = batch(100, 90, count_changes={
        "final_good": 100, "reworked_good": 10, "scrap": 0, "rework_cycles": 50,
    })
    metric = {"key": "pvt_yield", "stage": "pvt", "name": "整机直通率", "minimum_percent": 95}
    result = calculate(metric, [fixed(value)])
    assert result["state"] == "unmet" and result["percent"] == 90
    assert result["total"] == 100 and result["counts"]["pass"] == 90
    assert result["rule_version"] == "pilot_first_pass_yield@1"
    assert "gate_state" not in result


def test_pvt_threshold_and_unknown_partition_follow_the_pilot_owner():
    metric = {"key": "pvt_yield", "stage": "pvt", "name": "整机直通率", "minimum_percent": 95}
    value = batch(100, 95)
    assert calculate(metric, [fixed(value)])["state"] == "met"
    unknown = batch(100, 95, count_changes={"first_failed": 4, "first_unknown": 1})
    result = calculate(metric, [fixed(unknown)])
    assert result["state"] == "unknown" and result["percent"] is None
    with pytest.raises(DomainError):
        calculate(metric, [fixed(value), fixed(value)])


def test_pvt_cannot_use_a_functional_test_projection_as_whole_unit_yield():
    metric = {"key": "pvt_yield", "stage": "pvt", "name": "整机直通率", "minimum_percent": 95}
    stage = {"metrics": [metric]}
    bindings = {"pvt_yield": [{"id": "test-projection", "revision": 1}]}
    result, reads = evaluate(None, None, None, stage, deepcopy(bindings))
    assert result[0]["state"] == "unknown" and reads == []
    with pytest.raises(DomainError) as invalid:
        evaluate(None, None, None, stage, bindings, strict=True)
    assert invalid.value.code == "VALIDATION_FAILED"

from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.domain.projects.governance.metrics import calculate
from pdos_next.domain.projects.governance.schemas import ReviewPayload
from pdos_next.errors import DomainError


def projection(passed, failed=0, unknown=0, *, final=True):
    return {
        "id": str(uuid4()), "revision": 1, "run_id": str(uuid4()),
        "basis_sha256": "a" * 64, "rules_version": "test_results@1", "final": final,
        "computed_results": [
            {"coverage": {"sample_id": str(uuid4()), "item_id": "pressure"}, "result": result}
            for result in [*(["pass"] * passed), *(["fail"] * failed),
                           *(["indeterminate"] * unknown)]
        ],
    }


@pytest.mark.parametrize("passed,failed,unknown,expected", [
    (19, 1, 0, "met"), (18, 2, 0, "unmet"), (19, 0, 1, "unknown"), (0, 0, 0, "unknown"),
])
def test_versioned_coverage_indicator(passed, failed, unknown, expected):
    metric = {"key": "evt_pass", "name": "EVT 合格率", "minimum_percent": 95}
    result = calculate(metric, [projection(passed, failed, unknown)])
    assert result["state"] == expected
    assert result["total"] == passed + failed + unknown
    assert result["rule_version"] == "fixed_test_coverage_pass_percent@1"
    assert "gate_state" not in result


def test_incomplete_or_unbound_results_remain_unknown_and_duplicates_fail():
    metric = {"key": "evt_pass", "name": "EVT 合格率", "minimum_percent": 95}
    value = projection(20)
    with pytest.raises(DomainError) as duplicate:
        calculate(metric, [value, value])
    assert duplicate.value.code == "VALIDATION_FAILED"
    assert calculate(metric, [projection(20, final=False)])["state"] == "unknown"
    assert calculate(metric, [])["state"] == "unknown"


def test_old_review_payload_and_duplicate_metric_binding():
    value = {"project_id": str(uuid4()), "expected_project_revision": 1,
             "expected_governance_revision": 1, "reason": "Synthetic fixed review",
             "stage_id": str(uuid4())}
    assert "metric_bindings" not in ReviewPayload.model_validate(value).model_dump(mode="json")
    binding = {"key": "evt_pass", "projections": [{"id": str(uuid4()), "revision": 1}]}
    with pytest.raises(ValidationError):
        ReviewPayload.model_validate({**value, "metric_bindings": [binding, binding]})

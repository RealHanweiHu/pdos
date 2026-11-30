from types import SimpleNamespace
from uuid import uuid4

import pytest
from pydantic import ValidationError

from pdos_next.domain.categories.preproject.schemas import G0Submit, ItemInput
from pdos_next.domain.categories.preproject.views import maturity
from pdos_next.domain.projects.tracking import ConceptCost, commercial_goals, cost_view


def test_missing_inputs_are_explained_without_changing_old_command_fingerprints():
    payload = G0Submit(proposal_id=uuid4(), expected_revision=1, reviewer_id=uuid4())
    assert "missing_inputs_reason" not in payload.model_dump(mode="json")
    assert maturity({"items": []})["missing_submission_inputs"] == ["关键规格", "依据"]
    with pytest.raises(ValidationError):
        G0Submit(**payload.model_dump(), missing_inputs_reason=" ")


def test_approved_goals_preserve_zero_and_refuse_to_choose_a_conflicting_target():
    source = {"cost": {"amount": "10.25", "currency": "CNY"}, "volume": {"amount": 0}}
    items = [
        {"kind": "commercial_target", "content": source},
        {"kind": "section", "content": {"key": "launch_window", "text": "2027-06-01"}},
    ]
    goals = commercial_goals({"items": items})
    assert goals["cost"] == {"amount": "10.25", "currency": "CNY"}
    assert goals["volume"]["amount"] == "0" and goals["launch_window"] == "2027-06-01"
    other = {"cost": {"amount": "10.25", "currency": "USD"}}
    assert "cost" not in commercial_goals(
        {"items": [*items, {"kind": "commercial_target", "content": other}]}
    )
    assert "tooling" not in ItemInput(kind="commercial_target", content=source).content


@pytest.mark.parametrize(
    ("currency", "target", "estimate", "expected"),
    [
        ("CNY", None, "10.35", "0.10"),
        ("USD", None, "10.35", None),
        ("USD", "0", "0", "0"),
        ("CNY", "9", None, None),
    ],
)
def test_only_comparable_unit_costs_have_a_delta(currency, target, estimate, expected):
    data = ConceptCost(
        kind="cost",
        expected_revision=1,
        currency=currency,
        target=target,
        estimate=estimate,
        basis="合成供应报价",
        request_key=uuid4(),
    )
    latest = SimpleNamespace(body=data.model_dump(mode="json"), cost_revision=2)
    value = cost_view({"cost": {"amount": "10.25", "currency": "CNY"}}, latest)
    assert value["delta"] == expected
    assert cost_view(None, None)["goals_readable"] is False


@pytest.mark.parametrize(
    "patch", [{"estimate": "-1"}, {"currency": "元"}, {"target": None, "estimate": None}]
)
def test_invalid_cost_inputs_are_rejected_before_writing(patch):
    values = dict(
        kind="cost",
        expected_revision=0,
        currency="CNY",
        target=None,
        estimate="10",
        basis="合成报价",
        request_key=uuid4(),
    )
    with pytest.raises(ValidationError):
        ConceptCost(**(values | patch))

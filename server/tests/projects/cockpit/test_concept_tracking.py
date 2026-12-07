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


def _entry(includes_tax=None, estimate="42.20", at=None):
    data = ConceptCost(
        kind="cost",
        expected_revision=1,
        currency="CNY",
        estimate=estimate,
        basis="合成供应报价",
        request_key=uuid4(),
        includes_tax=includes_tax,
    )
    return SimpleNamespace(body=data.model_dump(mode="json"), cost_revision=2, created_at=at)


def test_d848_amounts_on_different_tax_bases_are_not_subtracted():
    from datetime import UTC, datetime

    assert "includes_tax" not in _entry().body  # earlier entries keep their exact body
    taxed = {"cost": {"amount": "39.50", "currency": "CNY", "includes_tax": True}}
    value = cost_view(taxed, _entry(includes_tax=False))
    assert value["delta"] is None and value["delta_note"] == "含税口径不同，无法比较"
    same = cost_view(taxed, _entry(includes_tax=True))
    assert same["delta"] == "2.70" and same["delta_note"] is None
    half = cost_view(taxed, _entry())
    assert half["delta"] == "2.70" and half["delta_note"] == "一方未注明是否含税"
    plain = cost_view({"cost": {"amount": "39.50", "currency": "CNY"}}, _entry())
    assert plain["delta"] == "2.70" and plain["delta_note"] is None
    # A newer complete trial-round estimate replaces the hand-entered one and says so.
    old = datetime(2026, 12, 1, tzinfo=UTC)
    build = {
        "amount": "41.00",
        "currency": "CNY",
        "includes_tax": False,
        "label": "不含税、仅物料、不含一次性费用",
        "build": "EVT-1",
        "at": datetime(2026, 12, 5, tzinfo=UTC),
    }
    untaxed = {"cost": {**taxed["cost"], "includes_tax": False}}
    newer = cost_view(untaxed, _entry(at=old), build)
    assert newer["estimate"] == "41.00" and newer["estimate_source"] == "build"
    assert newer["delta"] == "1.50" and "EVT-1" in newer["estimate_label"]
    assert newer["manual_estimate"] == "42.20"
    stale = cost_view(taxed, _entry(at=datetime(2026, 12, 6, tzinfo=UTC)), build)
    assert stale["estimate_source"] == "manual" and stale["estimate"] == "42.20"


def test_d848_goal_tax_basis_survives_from_the_approved_document():
    item = {
        "kind": "commercial_target",
        "content": {"cost": {"amount": "10", "currency": "CNY", "includes_tax": False}},
    }
    assert commercial_goals({"items": [item]})["cost"] == {
        "amount": "10",
        "currency": "CNY",
        "includes_tax": False,
    }

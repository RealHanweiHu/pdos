"""Deterministic supply and trial recovery options (D241, P80): pure, no database."""

from pdos_next.domain.manufacturing.supply_execution import recovery


def _line(item, material, *, secured_gap, potential_gap, critical=False, uses=(), unit="pcs"):
    return {
        "demand": {"item_id": item, "material_id": material, "unit": unit, "critical": critical},
        "secured_gap": secured_gap,
        "potential_gap": potential_gap,
        "uses": list(uses),
    }


def _kinds(line):
    return [option["kind"] for option in line["options"]]


def test_covered_lines_have_no_options_and_order_is_fixed():
    result = recovery.shortage_options(
        {
            "lines": [
                _line("a", "m-a", secured_gap="0", potential_gap="0"),
                _line("b", "m-b", secured_gap="5", potential_gap="5"),
                _line("c", "m-c", secured_gap="2", potential_gap="2", critical=True),
                _line("d", "m-d", secured_gap="9", potential_gap="9"),
            ]
        }
    )
    # Critical first, then the larger secured gap; covered lines are not listed.
    assert [line["item_id"] for line in result["lines"]] == ["c", "d", "b"]
    assert result["short_lines"] == 3 and result["version"] == recovery.VERSION
    assert "承诺不等于到货" in result["notice"]


def test_open_commitment_is_expedited_and_never_counts_as_closed():
    commitments = [
        {
            "commitment_id": "k1",
            "revision": 2,
            "material_id": "m-b",
            "state": "open",
            "body": {"supplier_ref": "S-01", "promised_at": "2026-12-02T00:00:00+08:00"},
            "follow_up": {"check_due": True},
        },
        {"commitment_id": "k2", "material_id": "m-b", "state": "closed", "body": {}},
    ]
    [line] = recovery.shortage_options(
        {"lines": [_line("b", "m-b", secured_gap="5", potential_gap="5")]}, commitments
    )["lines"]
    assert _kinds(line) == ["expedite", "replan"]
    expedite = line["options"][0]
    assert expedite["operation"] == "supply.commitment.record" and expedite["tier"] == "T0"
    assert expedite["inputs"] == {
        "commitment_id": "k1",
        "revision": 2,
        "supplier_ref": "S-01",
        "promised_at": "2026-12-02T00:00:00+08:00",
        "check_due": True,
    }
    assert "仅有承诺不算完成" in expedite["done_when"]
    assert any("supply.snapshot.record" in step for step in expedite["verification"])


def test_alternate_and_borrow_close_the_potential_gap_without_replanning():
    uses = [
        {"kind": "unreserved_candidate", "qualification_id": "q-9", "quantity_in_demand_unit": "2",
         "pool": {"pool_id": "p-alt"}},
        {"kind": "unreserved_candidate", "quantity_in_demand_unit": "3",
         "pool": {"pool_id": "p-2"}},
    ]
    [line] = recovery.shortage_options(
        {"lines": [_line("e", "m-e", secured_gap="5", potential_gap="0", uses=uses)]}
    )["lines"]
    assert _kinds(line) == ["expedite", "alternate", "borrow"]
    alternate = line["options"][1]
    assert alternate["operation"] == "supply.alternate.approve"
    assert alternate["tier"] == "T2-prepare-only" and alternate["named_decision"] is True
    assert alternate["inputs"]["qualification_ids"] == ["q-9"]
    assert "BOM 不改" in alternate["done_when"]
    borrow = line["options"][2]
    assert borrow["operation"] == "work.task.assign" and borrow["tier"] == "T1"
    assert borrow["inputs"]["pools"] == ["p-2"] and borrow["inputs"]["candidate_quantity"] == "3"


def test_unknown_gap_still_offers_replan_and_trial_anomaly_offers_retrial():
    [line] = recovery.shortage_options(
        {"lines": [_line("f", "m-f", secured_gap=None, potential_gap=None)]}
    )["lines"]
    assert line["gap_known"] is False and _kinds(line) == ["replan"]

    assert recovery.trial_options({"id": "t1", "disposition": "accepted"}) is None
    trial = recovery.trial_options(
        {"id": "t1", "trial_round": "T1", "disposition": "rejected", "problems": ["缩水", "毛边"]}
    )
    assert [option["kind"] for option in trial["options"]] == ["retrial", "replan"]
    retrial = trial["options"][0]
    assert retrial["operation"] == "npi.tooltrial.create" and retrial["tier"] == "T1"
    assert retrial["inputs"] == {"previous_round": "T1", "problems": ["缩水", "毛边"]}
    assert "不修改本轮" in retrial["done_when"]

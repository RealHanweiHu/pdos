"""D433: one shared BOM, two declared lines and approvals on a private Build."""

from datetime import timedelta

from manufacturing.test_alternate_approval_pg import (  # noqa: F401 - fixture dependencies
    accepted_work,
    alternate_work,
    approve,
    known_configuration,
    later,
    launch_work,
    operational_work,
    ready_work,
    results_work,
)
from projects.test_project_first_plan import accepted, cmd

from builds.test_build_demand import compute
from pdos_next.core.clock import using_clock
from pdos_next.core.models import now
from tests.d47_support import confirmed, get, headers_for


def alternate_rule(setup, bom_id, reader=None):
    response = get(
        setup,
        f"configurations/boms/{bom_id}/review",
        headers_for(setup, reader) if reader else setup.headers,
    )
    assert response.status_code == 200, response.text
    card = response.json()["rules"]
    assert card["alternate_approvals"] == "connected"
    rule = next(rule for rule in card["rules"] if rule["code"] == "unqualified_alternate")
    return rule["status"], {item["key"] for item in rule["items"]}


def test_rule_reads_only_effective_approvals_of_visible_builds_on_this_version(
    setup,
    alternate_work,  # noqa: F811 - imported pytest fixture
):
    work = alternate_work
    config = work["supply"]
    source = config["source"]
    catalog = get(setup, "configurations").json()
    original = next(
        row for row in catalog["engineering"] if row["id"] == config["engineering"]["subject_id"]
    )
    alternate = original["bom"]["lines"][0]["part_id"]
    common = {
        "reason": "Synthetic scoped approval",
        "sources": original["sources"],
        "visibility": "category",
    }

    def save(operation, payload):
        return accepted(setup, cmd(setup, operation, {**common, **payload}, source))[0]

    line = {
        "quantity": "1",
        "unit": "ea",
        "alternates": [{"part_id": alternate, "expected_part_revision": 1}],
    }
    bom = save(
        "engineering.bom.revise",
        {
            "name": "Shared BOM with two alternate declarations",
            "lines": [
                {**line, "key": key, "part": {"name": f"Target {key}"}} for key in ("left", "right")
            ],
        },
    )
    bom_id = bom["subject_id"]
    engineering = save(
        "engineering.configuration.create",
        {
            "name": "Engineering for shared BOM",
            "definition_id": original["definition_id"],
            "expected_definition_revision": original["definition_revision"],
            "bom_id": bom_id,
            "expected_bom_revision": 1,
        },
    )
    process = save(
        "npi.process.revise",
        {
            "name": "Owner-only process",
            "visibility": "private",
            "engineering_configuration_id": engineering["subject_id"],
            "expected_engineering_revision": 1,
            "operations": [{"key": "assembly", "name": "Assembly", "kind": "assembly"}],
        },
    )
    build = compute(setup, {**config, "engineering": engineering, "process": process})
    missing = ("warn", {"left", "right"})
    assert alternate_rule(setup, bom_id) == missing
    expiry = now() + timedelta(minutes=5)

    def approve_line(key, valid_until=None):
        command = approve(setup, work, valid_until=valid_until)
        command["payload"]["scope"].update(
            item_id=key,
            build_id=build["build_id"],
            alternate_material_id=alternate,
        )
        return confirmed(setup, command)[0]

    left = approve_line("left", expiry.isoformat())
    assert alternate_rule(setup, bom_id) == ("warn", {"right"})
    approve_line("right")
    assert alternate_rule(setup, bom_id) == ("pass", set())
    assert alternate_rule(setup, bom_id, setup.peer) == missing
    with using_clock(lambda: expiry):
        assert alternate_rule(setup, bom_id) == ("warn", {"left"})

    saved = next(row for row in get(setup, "configurations").json()["boms"] if row["id"] == bom_id)
    revision = save(
        "engineering.bom.revise",
        {
            "name": saved["name"],
            "previous_id": bom_id,
            "expected_previous_revision": 1,
            "lines": [
                {
                    **line,
                    "key": row["key"],
                    "part_id": row["part_id"],
                    "expected_part_revision": 1,
                    "quantity": "2",
                }
                for row in saved["lines"]
            ],
        },
    )
    assert alternate_rule(setup, revision["subject_id"]) == missing
    assert alternate_rule(setup, bom_id) == ("pass", set())
    confirmed(setup, later(setup, left, 1, "revoke"))
    assert alternate_rule(setup, bom_id) == ("warn", {"left"})

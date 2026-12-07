"""B4 (D811): the cockpit names each project's customers from its approved 立项书.

Read under the reader's row security: a reader who cannot open the 立项书 sees no customer.
"""
# ruff: noqa: F811 -- explicitly imported marked database fixtures

from tests.agent.kernel.test_m3_original_binding_pg import QUOTE, uploaded
from tests.categories.preproject.test_g0 import create, decide_request, payload, save, submit
from tests.categories.preproject.test_g0 import work as work
from tests.originals.test_original_security import security_work as security_work

COCKPIT = "/v1/personal/project-cockpit"


def row(work, actor, project_id):
    response = work.client.get(COCKPIT, headers={"Authorization": f"Bearer {work.tokens[actor]}"})
    assert response.status_code == 200, response.text
    return next((r for r in response.json()["items"] if r["project"]["id"] == project_id), None)


def test_cockpit_rows_carry_the_customers_of_the_approved_proposal(work, security_work):
    _, version = uploaded(work, security_work)
    arguments = payload(work)
    arguments.update(
        entry_kind="customer_request",
        customer_identities=["合成客户甲", " 合成客户乙 ", "合成客户甲"],
        source_refs=[{"type": "original", "id": str(version), "version": 1, "line": 1,
                      "quote": QUOTE}],
    )
    proposal_id, _ = create(work, arguments)
    submit(work, proposal_id)
    request = decide_request(work, proposal_id)
    request["payload"]["project"]["owner_id"] = str(work.human)
    approved, _ = save(work, request, actor=work.peer)
    project_id = approved["result"]["project_id"]

    mine = row(work, work.human, project_id)
    assert mine is not None and mine["customers"] == ["合成客户乙", "合成客户甲"]
    # A person of another tenant never sees the project, let alone its customers.
    assert row(work, work.other_human, project_id) is None


def test_projects_without_a_customer_proposal_have_no_customers(work):
    proposal_id, _ = create(work, payload(work))
    submit(work, proposal_id)
    request = decide_request(work, proposal_id)
    request["payload"]["project"]["owner_id"] = str(work.human)
    approved, _ = save(work, request, actor=work.peer)
    assert row(work, work.human, approved["result"]["project_id"])["customers"] == []

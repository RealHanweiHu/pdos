"""P258 / D857: issues and risks are one project list, told apart by type.

A native G0 risk and a logged issue or risk are followed up the same way (update, close,
reopen) in the tracking event log. Counts in the overview, the manager cockpit and the
personal decide queue all follow that one list. Synthetic data only, real PostgreSQL/HTTP.
"""

# ruff: noqa: F811 -- pytest imports fixtures by name
from uuid import uuid4

import pytest
from g0_fixture import add_category_human
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from tests.categories.preproject.test_g0 import create, decide_request, payload, save, submit
from tests.categories.preproject.test_g0 import work as work  # noqa: F401

COCKPIT = "/v1/personal/project-cockpit"


def test_issues_and_risks_share_one_list_and_counts_follow_it(work):
    performer = add_category_human(work, name="Synthetic G0 risk follow-up person")
    outsider = add_category_human(work, name="Synthetic category reader")
    proposal_id, _ = create(work, payload(work))
    submit(work, proposal_id)
    request = decide_request(work, proposal_id)
    request["payload"]["project"]["owner_id"] = str(work.human)
    for arrangement in request["payload"]["dispositions"]:
        arrangement["owner_id"] = str(performer)
    approved, _ = save(work, request, actor=work.peer)
    pid, project_id = approved["result"]["product_id"], approved["result"]["project_id"]
    root = f"/v1/categories/{work.category}/products/{pid}/projects/{project_id}"

    def headers(actor):
        return {"Authorization": f"Bearer {work.tokens[actor]}"}

    def post(body, status=201, actor=None):
        body = {"request_key": str(uuid4()), **body}
        response = work.client.post(
            root + "/tracking", json=body, headers=headers(actor or work.human)
        )
        assert response.status_code == status, response.text
        return response.json()

    def listing(actor=None):
        response = work.client.get(root + "/tracking", headers=headers(actor or work.human))
        assert response.status_code == 200, response.text
        return {item["id"]: item for item in response.json()["items"]}

    def cockpit_row():
        response = work.client.get(COCKPIT, headers=headers(work.human))
        assert response.status_code == 200, response.text
        return next(r for r in response.json()["items"] if r["project"]["id"] == project_id)

    def overview():
        response = work.client.get(root + "/overview", headers=headers(work.human))
        assert response.status_code == 200, response.text
        return response.json()["risks"]

    def decide_queue(actor):
        response = work.client.get(
            "/v1/personal/attention",
            params={"queue": "decide", "page_size": 100},
            headers=headers(actor),
        )
        assert response.status_code == 200, response.text
        return {item["id"] for item in response.json()["items"]}

    items = listing()
    g0_risks = [i for i in items.values() if i["type"] == "risk" and i["origin"] == "g0"]
    assert g0_risks and all(i["status"] == "open" for i in g0_risks)
    risk = g0_risks[0]
    assert risk["assignee"]["id"] == str(performer) and risk["source"] == "g0"
    assert cockpit_row()["risk_count"] == len(g0_risks) == len(overview()["risks"])
    assert f"project_risk:{risk['id']}" in decide_queue(performer)

    # A logged risk and a logged issue join the same list; each type is counted on its own.
    logged_risk = post(
        {
            "kind": "issue",
            "type": "risk",
            "severity": "high",
            "source": "supplier",
            "description": "电机供应商交期可能推迟两周",
        }
    )
    issue = post({"kind": "issue", "source": "review", "description": "外壳卡扣过紧"})
    items = listing()
    assert items[logged_risk["id"]]["type"] == "risk"
    assert items[logged_risk["id"]]["severity"] == "high"
    assert items[issue["id"]]["type"] == "issue" and items[issue["id"]]["severity"] is None
    row = cockpit_row()
    assert row["risk_count"] == len(g0_risks) + 1
    assert row["metrics"]["open_issues"] == len(overview()["issues"]) == 1
    assert {r["id"] for r in overview()["risks"]} >= {risk["id"], logged_risk["id"]}

    # Update changes only what was sent; null clears a field, and a retry is idempotent.
    update = {
        "kind": "update",
        "issue_id": issue["id"],
        "severity": "medium",
        "due_date": "2027-01-15",
        "request_key": str(uuid4()),
    }
    first = post(update)
    assert post(update)["id"] == first["id"]
    post(update | {"severity": "low"}, 409)
    post({"kind": "update", "issue_id": issue["id"], "due_date": None})
    changed = listing()[issue["id"]]
    assert changed["severity"] == "medium" and changed["due_date"] is None
    assert changed["description"] == "外壳卡扣过紧"
    post({"kind": "update", "issue_id": issue["id"]}, 422)

    # The person the G0 decision named may follow the risk up without being a member;
    # someone who is neither may not.
    post({"kind": "close", "issue_id": risk["id"], "resolution": "无关"}, 403, outsider)
    closing = {"kind": "close", "issue_id": risk["id"], "resolution": "已确认供应商备料"}
    post(closing, 201, performer)
    assert listing()[risk["id"]]["status"] == "closed"
    assert cockpit_row()["risk_count"] == len(g0_risks)
    assert f"project_risk:{risk['id']}" not in decide_queue(performer)
    post({"kind": "close", "issue_id": risk["id"], "resolution": "再关一次"}, 409)

    # Reopen and close again: a closed item is not final, and the history keeps both closes.
    post({"kind": "reopen", "issue_id": risk["id"], "reason": "备料批次不符"})
    assert f"project_risk:{risk['id']}" in decide_queue(performer)
    post({"kind": "reopen", "issue_id": risk["id"], "reason": "重复"}, 409)
    post({"kind": "close", "issue_id": risk["id"], "resolution": "换批次后复核通过"})
    final = listing()[risk["id"]]
    assert final["status"] == "closed" and final["reopened"] == 1
    assert final["resolution"] == "换批次后复核通过"
    assert [event["kind"] for event in final["history"]] == ["close", "reopen", "close"]
    assert final["history"][0]["by"]["id"] == str(performer)

    # Reassigning a G0 risk moves it to the new person's decide queue.
    post({"kind": "reopen", "issue_id": risk["id"], "reason": "改由负责人跟进"})
    post({"kind": "update", "issue_id": risk["id"], "assignee_id": str(work.human)})
    assert f"project_risk:{risk['id']}" not in decide_queue(performer)
    assert f"project_risk:{risk['id']}" in decide_queue(work.human)

    post({"kind": "close", "issue_id": str(uuid4()), "resolution": "不存在"}, 404)

    # The database keeps the shape even when the service is bypassed.
    with Session(work.admin) as session, pytest.raises(IntegrityError):
        session.execute(
            text(
                "INSERT INTO project_tracking_entries (id, tenant_id, category_id, product_id,"
                " project_id, created_at, actor_id, request_key, kind, body)"
                " VALUES (:id, :tenant, :category, :product, :project, now(), :actor, :key,"
                " 'close', '{}'::jsonb)"
            ),
            {
                "id": uuid4(),
                "tenant": work.tenant,
                "category": work.category,
                "product": pid,
                "project": project_id,
                "actor": work.human,
                "key": uuid4(),
            },
        )
        session.flush()

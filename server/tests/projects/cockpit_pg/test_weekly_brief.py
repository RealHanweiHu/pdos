"""D812 / P240: the weekly page reads the cockpit's own projects and the week's real changes."""

from uuid import uuid4

from g0_fixture import add_category_human, create_g0_project

from projects.cockpit_pg.test_cockpit import auth, overview_path, read_cockpit, row_for

WEEKLY = "/v1/personal/project-cockpit/weekly"


def read_weekly(setup, person, **params):
    response = setup.client.get(WEEKLY, params=params, headers=auth(setup, person))
    assert response.status_code == 200, response.text
    return response.json()


def line_for(page, project_id):
    return next((line for line in page["projects"] if line["id"] == str(project_id)), None)


def test_weekly_page_agrees_with_the_cockpit_and_counts_this_week_s_issues(setup):
    created = create_g0_project(
        setup,
        extra_items=[
            {
                "kind": "commercial_target",
                "content": {"cost": {"amount": "39.50", "currency": "CNY"}},
            }
        ],
    )
    root = overview_path(setup, created.product_id, created.project_id).removesuffix("/overview")

    def post(body):
        response = setup.client.post(
            root + "/tracking", json=body, headers=auth(setup, setup.human)
        )
        assert response.status_code == 201, response.text
        return response.json()

    quiet = read_weekly(setup, setup.human)
    assert quiet["version"] == "weekly-brief/v1" and "没有经过模型" in quiet["basis"]
    line = line_for(quiet, created.project_id)
    assert (line["opened"], line["closed"], line["open_issues"], line["new"]) == (0, 0, 0, True)
    assert "成本：没有项目的估算高于目标。" in quiet["text"]

    issue = post({"kind": "issue", "source": "tool_trial", "description": "T1 泵筒合模线需复核",
                  "request_key": str(uuid4())})
    post({"kind": "issue", "source": "review", "description": "进风格栅脱模角偏小",
          "request_key": str(uuid4())})
    post({"kind": "cost", "expected_revision": 0, "currency": "CNY", "estimate": "42.20",
          "basis": "预估电芯、机芯与装配", "request_key": str(uuid4())})

    board, page = read_cockpit(setup, setup.human), read_weekly(setup, setup.human)
    # The same projects, in the cockpit's order, with the cockpit's own numbers.
    assert [line["id"] for line in page["projects"]] == [
        row["project"]["id"] for row in board["items"]
    ]
    row, line = row_for(board, created.project_id), line_for(page, created.project_id)
    assert line["open_issues"] == row["metrics"]["open_issues"] == 2
    assert line["cost_delta"] == row["metrics"]["cost_delta"] == "2.70"
    assert line["health"]["state"] == row["health"]["state"]
    assert line["delay_days"] == row["next_node"]["delay_days"]
    assert (line["opened"], line["closed"]) == (2, 0)
    assert [item["id"] for item in page["over_cost"]] == [str(created.project_id)]
    assert page["headline"]["issues_opened"] == 2 and page["headline"]["over_cost"] == 1
    assert page["headline"]["projects"] == len(board["items"])
    assert f"成本超目标 1 个：{line['name']} 单件成本高出 2.70 CNY。" in page["text"]
    assert f"（{line['name']} 新开 2）。" in page["text"]

    post({"kind": "close", "issue_id": issue["id"], "resolution": "样件已复核",
          "request_key": str(uuid4())})
    after = line_for(read_weekly(setup, setup.human, timezone="America/Los_Angeles"),
                     created.project_id)
    assert (after["opened"], after["closed"], after["open_issues"]) == (2, 1, 1)

    # Someone who cannot read the private project gets a page without it, not its numbers.
    outsider = add_category_human(setup, name="未加入私有项目的成员")
    other = read_weekly(setup, outsider)
    assert line_for(other, created.project_id) is None
    assert other["headline"]["issues_opened"] == 0 and other["headline"]["over_cost"] == 0

"""D425: the 我的工作 export carries 要我决定's 小Pai runs, labelled as AI drafts."""

from pdos_next.domain.exports.workbook import AI_LABEL
from tests.agent.kernel.test_domain_candidates_pg import fixture, prepare
from tests.exports.test_export_pg import auth, book, data_rows


def test_my_work_export_lists_the_runs_waiting_on_me(setup):
    f = fixture(setup)
    prepare(f)
    listed = setup.client.get("/v1/personal/run-decisions", headers=auth(setup, setup.human))
    assert listed.status_code == 200, listed.text
    [run] = [r for r in listed.json()["runs"] if r["run_id"] == str(f.scope.run_id)]

    workbook = book(
        setup.client.get("/v1/personal/exports/my-work", headers=auth(setup, setup.human))
    )
    assert workbook.sheetnames[-1] == "小Pai 运行"
    rows = data_rows(workbook["小Pai 运行"])
    assert len(rows) == len(listed.json()["runs"])
    [row] = rows
    assert row[1:7] == [run["goal"], None, "进行中", len(run["candidates"]), 0, None]
    assert row[7] == run["category"]["name"] and row[8] == run["created_at"]
    # The pending candidates are 小Pai's drafts until the person confirms them.
    assert row[0] == AI_LABEL and row[1]
    # Another person's export does not carry my runs.
    other = book(setup.client.get("/v1/personal/exports/my-work", headers=auth(setup, setup.peer)))
    assert data_rows(other["小Pai 运行"]) == []

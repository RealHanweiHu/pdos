"""D426: 要我决定 reads older runs page by page, from where the last page stopped."""

from datetime import timedelta

from sqlalchemy.orm import Session

from pdos_next.agent.session.models import AgentRun
from pdos_next.domain.my_work import run_decisions
from tests.agent.kernel.test_candidate_package_pg import group, headers
from tests.agent.kernel.test_domain_candidates_pg import fixture, prepare

PATH = "/v1/personal/run-decisions"


def page(setup, **params):
    response = setup.client.get(PATH, headers=headers(setup), params=params)
    assert response.status_code == 200, response.text
    return response.json()


def created(setup, f):
    with Session(setup.admin) as s:
        return s.get(AgentRun, f.scope.run_id).created_at


def test_before_reads_only_older_runs_and_a_cut_page_says_where_to_go_on(setup, monkeypatch):
    first = fixture(setup)
    prepare(first)
    second = fixture(setup)
    prepare(second)
    older, newer = sorted((first, second), key=lambda f: created(setup, f))
    at = created(setup, newer)

    assert group(page(setup, before=(at + timedelta(seconds=1)).isoformat()), newer.scope.run_id)
    assert group(page(setup, before=at.isoformat()), newer.scope.run_id) is None
    # A time without a zone is refused rather than guessed.
    naive = setup.client.get(PATH, headers=headers(setup),
                             params={"before": at.replace(tzinfo=None).isoformat()})
    assert naive.status_code == 422

    monkeypatch.setattr(run_decisions, "RUN_LIMIT", 1)
    cut = page(setup)
    assert cut["truncated"] is True
    assert [r["run_id"] for r in cut["runs"]] == [str(newer.scope.run_id)]
    assert cut["next_before"] is not None
    rest = page(setup, before=cut["next_before"])
    assert group(rest, older.scope.run_id) and group(rest, newer.scope.run_id) is None

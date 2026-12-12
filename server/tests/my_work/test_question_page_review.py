"""D941 review: batching pending turns keeps the review card for runs stopped for review."""

from types import SimpleNamespace
from uuid import uuid4

import pdos_next.agent.enterprise_search.assistant_answer as assistant_answer
from pdos_next.domain.my_work import run_decisions


class _Session:
    def scalars(self, _query):
        return SimpleNamespace(all=lambda: [])


def _needs_input(run_id):
    return SimpleNamespace(run_id=run_id, body={"type": "needs_input", "questions": []})


def test_a_run_stopped_for_review_shows_no_questions_and_an_asking_run_does(monkeypatch):
    review = SimpleNamespace(id=uuid4(), state="waiting_input", error_code="SOURCE_UNAVAILABLE")
    asking = SimpleNamespace(id=uuid4(), state="waiting_input", error_code=None)
    answered = SimpleNamespace(id=uuid4(), state="waiting_input", error_code=None)
    monkeypatch.setattr(assistant_answer, "hidden_runs", lambda _s, _runs: set())
    monkeypatch.setattr(
        run_decisions,
        "wait_events",
        lambda _s, _tenant, ids: [
            (_needs_input(run_id), uuid4() if run_id == answered.id else None) for run_id in ids
        ],
    )

    events, done, hidden = run_decisions._question_page(
        _Session(), SimpleNamespace(tenant_id=uuid4()), [review, asking, answered]
    )

    assert set(events) == {asking.id}
    assert done == {answered.id}
    assert hidden == set()

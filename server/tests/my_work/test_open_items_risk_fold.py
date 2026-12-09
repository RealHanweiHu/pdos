"""D905: the project issue list is folded once per read, not once per G0 risk."""

from datetime import date
from types import SimpleNamespace
from uuid import uuid4

from pdos_next.domain.my_work import views


class _Session:
    def __init__(self, rows):
        self.rows = rows

    def execute(self, _statement):
        return iter(self.rows)


def _item(project_id, kind, status="open"):
    return SimpleNamespace(
        id=uuid4(), project_id=project_id, kind=kind, title=kind, owner_id=uuid4(),
        due_date=date(2026, 12, 8), status=status,
    )


def test_risk_states_are_folded_once_for_many_risks(monkeypatch):
    project_id = uuid4()
    risks = [_item(project_id, "risk") for _ in range(5)]
    task = _item(project_id, "task")
    calls = []

    def fold(_session, _ctx, project_ids):
        calls.append(project_ids)
        return {risks[0].id: "closed"}

    monkeypatch.setattr(views, "_risk_states", fold)
    ctx = SimpleNamespace(tenant_id=uuid4(), requester_id=uuid4())
    items = views._open_items(_Session([*risks, task]), ctx, [project_id], mine=False)

    assert len(calls) == 1
    statuses = {item["id"]: item["status"] for item in items[project_id]}
    assert statuses[str(risks[0].id)] == "closed"
    assert all(statuses[str(r.id)] == "open" for r in risks[1:])
    assert statuses[str(task.id)] == "open"


def test_no_fold_without_a_risk(monkeypatch):
    project_id = uuid4()
    monkeypatch.setattr(views, "_risk_states", lambda *_: (_ for _ in ()).throw(AssertionError))
    ctx = SimpleNamespace(tenant_id=uuid4(), requester_id=uuid4())
    items = views._open_items(_Session([_item(project_id, "task")]), ctx, [project_id], mine=False)
    assert len(items[project_id]) == 1

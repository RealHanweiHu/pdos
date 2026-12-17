"""P226 project status read: overview numbers, rule-computed, private issues held back."""

from datetime import UTC, datetime
from types import SimpleNamespace as NS
from uuid import UUID

import pytest
from sqlalchemy.dialects import postgresql

from pdos_next.domain.projects.cockpit import portfolio, rules
from pdos_next.domain.projects.cockpit import status as module
from pdos_next.errors import DomainError

AT = datetime(2026, 11, 29, 8, 0, tzinfo=UTC)
CTX = NS(tenant_id=UUID(int=1), category_id=UUID(int=2), requester_id=UUID(int=3))
PRODUCT = NS(id=UUID(int=4), name="D16")
PROJECT = NS(
    id=UUID(int=5), revision=7, name="D16-01", status="active", owner_id=UUID(int=3),
    g0_decision_id=None,
)


def timeline(forecast=None, baseline=None, actual=None):
    return {
        "task_key": "gate",
        "forecast": {"latest_finish": forecast} if forecast else None,
        "baseline": {"latest_finish": baseline} if baseline else None,
        "commitments": [],
        "actual": actual,
    }


def governance(line):
    return {
        "template": {"key": "npi", "revision": 1},
        "stages": [{"key": "concept", "name": "概念", "status": "current"}],
        "current_stage": {"key": "concept", "name": "概念"},
        "completed": False,
        "health": {"state": "risk", "label": "有风险", "reason": "下一阶段节点预测晚于基线"},
        "gate": {"state": "UNKNOWN", "checks": [], "counts": {
            "checks_ready": 1, "checks_blocked": 0, "checks_unknown": 2, "checks_total": 3,
            "metrics_met": 0, "metrics_total": 1,
        }},
        "commitments": [
            {"id": "c1", "task_id": "t1", "promisor_id": UUID(int=8), "recipient_id": UUID(int=3),
             "promised_at": "2026-11-20T10:00:00+00:00", "fulfilled": False},
            {"id": "c2", "task_id": "t2", "promisor_id": UUID(int=8), "recipient_id": UUID(int=3),
             "promised_at": "2026-11-20T10:00:00+00:00", "fulfilled": True},
            {"id": "c3", "task_id": "t3", "promisor_id": UUID(int=8), "recipient_id": UUID(int=3),
             "promised_at": "2027-01-20T10:00:00+00:00", "fulfilled": False},
        ],
        # P253 step 3: lateness is open tasks past their due date (own or once-promised).
        "overdue_tasks": [
            {"task_id": "t1", "title": "泵测报告", "assignee_id": UUID(int=8),
             "due_at": "2026-11-20T10:00:00+00:00"},
        ],
        "timeline": line,
        "exit_outcomes": [],
        "next_gate_name": "概念出口",
    }


@pytest.mark.parametrize(
    "line",
    [
        None,
        timeline(),
        timeline("2026-12-10", "2026-12-01"),
        timeline("2026-11-20", "2026-12-01"),
        timeline("2026-12-10", "2026-12-01", actual="2026-12-04T09:00:00+00:00"),
        timeline("2026-12-10T23:30:00+08:00", "2026-12-01"),
        timeline("2026-12-10", None),
    ],
)
def test_delay_days_equals_the_manager_cockpit_row(line):
    gov = governance(line) | {"exit_conditions": []}
    entry = {
        "project": {
            "id": str(PROJECT.id), "name": "D16-01", "status": "active", "visibility": "category",
            "owner_id": str(PROJECT.owner_id), "governance": gov,
        },
        "category": {"id": "c", "name": "充气泵"},
        "product": {"id": "p", "name": "D16"},
    }
    row = portfolio._row(entry, risk_count=0, project_set=None, principal_id=PROJECT.owner_id)
    assert rules.delay_days(line) == row["next_node"]["delay_days"]


def test_delay_days_counts_whole_days_and_never_goes_negative():
    assert rules.delay_days(timeline("2026-12-10", "2026-12-01")) == 9
    assert rules.delay_days(timeline("2026-11-20", "2026-12-01")) == 0
    assert rules.delay_days(timeline("2026-12-10", None)) is None


@pytest.fixture
def reads(monkeypatch):
    state = NS(gov=governance(timeline("2026-12-10", "2026-12-01")), quality=[], queries=[])

    def scalars(query):
        state.queries.append(query)
        return state.quality

    session = NS(scalar=lambda _q: AT, scalars=scalars)
    monkeypatch.setattr(module, "_governance", lambda *_: state.gov)
    # D911: task progress has its own PG test; here it stays out of the recorded queries.
    monkeypatch.setattr(
        module, "task_progress",
        lambda *_, **__: {"available": True, "total": 0, "done": 0, "behind": 0, "points": []},
    )
    monkeypatch.setattr(
        module, "_People", lambda *_: lambda identity: {"id": str(identity), "name": "张工"}
    )
    monkeypatch.setattr(
        module.tracking, "project_cost",
        lambda *_: {"target": {"amount": "39.50", "currency": "CNY"}, "estimate": "42.20",
                    "currency": "CNY", "delta": "2.70", "can_edit": True},
    )
    logged = {
        "issue": [{"id": "i1", "type": "issue", "title": "卡扣断裂", "status": "open",
                   "risk": None, "recorded_at": "2026-11-28T00:00:00+00:00"}],
        "risk": [{"id": "r1", "type": "risk", "title": "电机交期", "status": "open",
                  "risk": "high", "recorded_at": "2026-11-29T00:00:00+00:00"}],
    }

    def summaries(*_, types=("issue", "risk")):
        state.types.append(types)
        return [item for kind in types for item in logged[kind]]

    state.types = []
    monkeypatch.setattr(module.tracking, "open_issue_summaries", summaries)
    # D981: 七天内到期, 外部等待超期 and the next trial Build have their own PG parity test.
    state.private = []

    def due_soon(*_, include_private, **__):
        state.private.append(("due_soon", include_private))
        return [{"kind": "task", "id": "t9", "title": "样机图纸", "due_at": "2026-12-01"}]

    def next_build(*_, include_private):
        state.private.append(("next_build", include_private))
        return {"available": True, "build": None, "not_started": 0, "unavailable_count": 0}

    monkeypatch.setattr(module.deadlines, "due_soon", due_soon)
    monkeypatch.setattr(module.deadlines, "read_waits", lambda *_: [
        {"id": "w1", "title": "图纸回复", "target": "供方", "responsible_id": None,
         "state": "open", "blocking": True, "visibility": "private",
         "clock": {"escalation": "check_due", "reasons": ["已到内部下次检查点"]}},
    ])
    monkeypatch.setattr(module, "_next_build", next_build)

    def issue_counts(*_, include_private):
        state.private.append(("issue_counts", include_private))
        return {key: {"open": 1, "closed": 0} for key in ("all", "issue", "risk", "quality")}

    monkeypatch.setattr(module.tracking, "project_issue_counts", issue_counts)
    state.session = session
    return state


def test_status_carries_the_overview_numbers_and_drops_page_affordances(reads):
    result = module.status(reads.session, CTX, PRODUCT, PROJECT)
    assert result["version"] == "project-status/v1" and result["as_of"] == AT.isoformat()
    assert result["project_id"] == str(PROJECT.id) and result["project_revision"] == 7
    assert result["stage"]["current"] == {"key": "concept", "name": "概念"}
    assert result["health"]["label"] == "有风险"
    assert result["next_node"]["delay_days"] == 9
    assert result["next_node"]["slip"]["state"] == "late"
    assert result["concept_cost"]["delta"] == "2.70" and "can_edit" not in result["concept_cost"]
    assert result["open_issues"]["total"] == 1 and not result["open_issues"]["truncated"]
    # D876: the overview's open issues leave risks out; they are their own block.
    assert [item["id"] for item in result["open_issues"]["items"]] == ["i1"]
    assert [item["id"] for item in result["open_risks"]["items"]] == ["r1"]
    assert sorted(reads.types) == [("issue",), ("risk",)]
    # Only the open task already past its due date, named, so no second read is needed.
    assert result["health"]["basis"]["overdue_tasks"] == ["t1"]
    assert [item["task_id"] for item in result["overdue_tasks"]["items"]] == ["t1"]
    assert result["overdue_tasks"]["items"][0]["assignee"]["name"] == "张工"
    assert "不必再读" in result["guidance"]
    assert result["due_soon"]["total"] == 1 and result["due_soon_window_days"] == 7
    # An unbound read leaves private waits, tasks and Builds out; a bound one carries them.
    assert result["overdue_waits"]["total"] == 0 and result["next_build"]["build"] is None
    bound = module.status(reads.session, CTX, PRODUCT, PROJECT, include_private=True)
    assert [item["id"] for item in bound["overdue_waits"]["items"]] == ["w1"]
    assert sorted(reads.private) == sorted(
        (read, bound) for read in ("due_soon", "next_build", "issue_counts")
        for bound in (False, True)
    )
    # D981: the governance page's and issue page's counts, as the server counted them.
    assert result["gate_counts"]["checks_ready"] == 1 and result["gate_counts"]["available"]
    assert result["issue_counts"]["risk"] == {"open": 1, "closed": 0}


def test_private_quality_issues_leave_only_with_private_context(reads):
    module.status(reads.session, CTX, PRODUCT, PROJECT)
    module.status(reads.session, CTX, PRODUCT, PROJECT, include_private=True)
    held, carried = (
        str(query.compile(dialect=postgresql.dialect())) for query in reads.queries
    )
    assert held.count("visibility !=") == carried.count("visibility !=") + 1


def test_unreadable_governance_is_stated_not_shown_as_empty(reads, monkeypatch):
    def refuse(*_):
        raise DomainError("SOURCE_UNAVAILABLE", "阶段依据暂不可读。")

    monkeypatch.setattr(module, "_governance", refuse)
    result = module.status(reads.session, CTX, PRODUCT, PROJECT)
    for key in ("stage", "health", "next_node", "overdue_tasks"):
        assert result[key]["available"] is False and result[key]["reason"] == "阶段依据暂不可读。"
    assert result["open_issues"]["available"] is True


def test_open_issues_are_capped_with_the_true_total(reads, monkeypatch):
    many = [
        {"id": f"i{n}", "title": "问题", "status": "open", "risk": None,
         "recorded_at": f"2026-11-{n % 28 + 1:02d}T00:00:00+00:00"}
        for n in range(module.ISSUE_LIMIT + 5)
    ]
    monkeypatch.setattr(
        module.tracking, "open_issue_summaries", lambda *_, types=(): many if types == ("issue",) else []
    )
    issues = module.status(reads.session, CTX, PRODUCT, PROJECT)["open_issues"]
    assert issues["total"] == module.ISSUE_LIMIT + 5 and issues["truncated"] is True
    assert len(issues["items"]) == module.ISSUE_LIMIT

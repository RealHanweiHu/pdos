"""D814 ③: 小Pai reads a project's change records through workspace.inspect."""

from dataclasses import replace
from datetime import UTC, datetime
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest
from sqlalchemy.dialects import postgresql

from pdos_next.agent.domain_bindings.primitive_facades import (
    available_kinds,
    unwrap_facade_request,
)
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.session import conversation_acl as acl
from pdos_next.domain.change.execution import project_summary
from pdos_next.errors import DomainError
from tests.agent.kernel.test_project_work_reads import harness  # noqa: F401

NAME = "project.changes.read"


def test_project_changes_is_a_project_kind_of_the_inspect_facade():
    registry = default_registry()
    project = NS(
        category_id=1,
        product_id=2,
        project_id=3,
        proposal_id=None,
        isolation="main",
        private_context=False,
        artifact_ids=(),
    )
    category = NS(**{**vars(project), "product_id": None, "project_id": None})
    assert "project_changes" in available_kinds(registry, "workspace.inspect", project)
    assert "project_changes" not in available_kinds(registry, "workspace.inspect", category)
    assert unwrap_facade_request(
        "workspace.inspect", {"kind": "project_changes", "params": {"status": "open"}}
    ) == (NAME, {"status": "open"})
    spec = registry.get(NAME)
    assert spec.superseded_by_facade and spec.tier == "READ" and spec.taint == "trusted"


@pytest.mark.parametrize("private_context", [False, True])
def test_the_read_passes_the_run_private_binding_and_the_status(
    harness,  # noqa: F811
    monkeypatch,
    private_context,
):
    seen = []

    def fake(session, ctx, product_id, project_id, *, status, include_private):
        seen.append((product_id, project_id, status, include_private, ctx.requester_id))
        return {"version": project_summary.VERSION, "total": 0, "items": []}

    monkeypatch.setattr(project_summary, "read", fake)
    harness.project.visibility = "private" if private_context else "category"
    harness.scope = replace(harness.scope, private_context=private_context)
    harness.run.private_context = private_context
    result = harness.port.call(harness.scope, {"status": "open"}, name=NAME)
    assert result["project_id"] == str(harness.scope.project_id)
    assert result["product_id"] == str(harness.scope.product_id)
    # Private changes leave only when the run has private project material bound.
    assert seen == [
        (
            harness.scope.product_id,
            harness.scope.project_id,
            "open",
            private_context,
            harness.scope.requester_id,
        )
    ]
    deps, _, unverified = acl.collect_call(NAME, {"status": "open"}, result, NS(id=uuid4()))
    assert unverified is True and NAME in acl.CURRENT_ONLY
    assert acl.dependency("project", harness.scope.project_id) in deps
    with pytest.raises(DomainError):
        harness.port.call(harness.scope, {"project_id": str(uuid4())}, name=NAME)
    with pytest.raises(DomainError):
        harness.port.call(harness.scope, {"status": "shipped"}, name=NAME)


def test_private_changes_are_left_out_unless_included():
    queries = []

    class Recording:
        def execute(self, query):
            queries.append(str(query.compile(dialect=postgresql.dialect())))
            return NS(all=lambda: [])

        def scalars(self, query):
            queries.append(str(query.compile(dialect=postgresql.dialect())))
            return []

    ctx = NS(tenant_id=uuid4(), requester_id=uuid4())
    project_summary.read(Recording(), ctx, uuid4(), uuid4(), include_private=False)
    assert queries and all("change_request_versions.visibility = " in q for q in queries)
    queries.clear()
    view = project_summary.read(Recording(), ctx, uuid4(), uuid4())
    # The page's rule stays: a private change is its owner's.
    assert all("change_request_versions.owner_id = " in q for q in queries)
    assert view["total"] == 0 and view["truncated"] is False and view["items"] == []


def at(day):
    return datetime(2026, 12, day, tzinfo=UTC).isoformat()


def test_an_order_summary_counts_the_latest_fact_per_plan_item():
    items = [
        {"id": "i1", "discipline": "engineering"},
        {"id": "i2", "discipline": "manufacturing"},
        {"id": "i3", "discipline": "manufacturing"},
    ]
    order = {
        "plan": {"items": items},
        "required_disciplines": ["engineering", "manufacturing", "customer"],
        "approvals": [
            {"discipline": "engineering", "at": at(2)},
            {"discipline": "manufacturing", "at": at(3)},
        ],
        "implementations": [
            {"item_id": "i1", "outcome": "failed", "occurred_at": at(4)},
            {"item_id": "i1", "outcome": "succeeded", "occurred_at": at(5)},  # Reconciled.
            {"item_id": "i2", "outcome": "unknown", "occurred_at": at(5)},
        ],
        "effectivity": [
            {"item_id": "i1", "stage": "sent", "outcome": "succeeded", "occurred_at": at(6)},
            {"item_id": "i1", "stage": "effective", "outcome": "succeeded", "occurred_at": at(7)},
        ],
        "verifications": [
            {"at": at(8), "fact": {"result": "fail", "applicable": True}},
            {"at": at(9), "fact": {"result": "pass", "applicable": True}},
        ],
        "closure": None,
    }
    summary = project_summary._order(order)
    assert summary["plan_items"] == 3
    assert summary["disciplines"] == ["engineering", "manufacturing"]
    assert summary["approvals"]["missing"] == ["customer"]
    assert summary["approvals"]["last_at"] == at(3)
    assert summary["implementation"] == {
        "succeeded": 1,
        "failed": 0,
        "unknown": 1,
        "not_recorded": 1,
    }
    assert summary["effectivity"] == {"effective:succeeded": 1}
    assert summary["verification"] == {"result": "pass", "applicable": True, "at": at(9)}
    assert summary["closed_at"] is None
    assert project_summary._order({**order, "closure": {"at": at(10)}})["closed_at"] == at(10)


def test_withdrawn_and_voided_changes_are_counted_and_never_open():
    """P277/D961a ended states: every state the table accepts is counted, so totals add up."""
    from typing import get_args

    from pdos_next.agent.domain_bindings.project_work_reads import ChangeFilter
    from pdos_next.domain.change.execution.models import ChangeRequestVersion

    states = set(project_summary.STATES)
    checks = " ".join(
        str(c.sqltext) for c in ChangeRequestVersion.__table__.constraints if hasattr(c, "sqltext")
    )
    accepted = checks.split("status IN (", 1)[1].split(")", 1)[0]
    assert {value.strip(" '") for value in accepted.split(",")} == states
    assert set(get_args(ChangeFilter)) == states | {"open"}
    assert states - set(project_summary.OPEN_STATES) == {"closed", "withdrawn", "voided"}

    class Counted:
        def execute(self, _query):
            return NS(all=lambda: [("draft", 1), ("closed", 2), ("withdrawn", 3), ("voided", 4)])

        def scalars(self, _query):
            return []

    ctx = NS(tenant_id=uuid4(), requester_id=uuid4())
    view = project_summary.read(Counted(), ctx, uuid4(), uuid4())
    assert view["total"] == sum(view["counts"].values()) == 10 and view["open_count"] == 1
    voided = project_summary.read(Counted(), ctx, uuid4(), uuid4(), status="voided")
    assert voided["total"] == 4

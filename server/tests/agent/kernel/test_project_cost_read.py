"""D814 ④: 小Pai reads each Build's newest cost estimate through workspace.inspect."""

from dataclasses import replace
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
from pdos_next.domain.manufacturing.cost_execution import project_cost
from pdos_next.errors import DomainError
from tests.agent.kernel.test_project_work_reads import harness  # noqa: F401

NAME = "project.cost.read"


def test_project_cost_is_a_project_kind_of_the_inspect_facade():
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
    assert "project_cost" in available_kinds(registry, "workspace.inspect", project)
    assert "project_cost" not in available_kinds(registry, "workspace.inspect", category)
    assert unwrap_facade_request("workspace.inspect", {"kind": "project_cost"}) == (NAME, {})
    spec = registry.get(NAME)
    assert spec.superseded_by_facade and spec.tier == "READ" and spec.taint == "trusted"


@pytest.mark.parametrize("private_context", [False, True])
def test_the_read_passes_the_run_private_binding(
    harness,  # noqa: F811
    monkeypatch,
    private_context,
):
    seen = []

    def fake(session, ctx, product_id, project_id, *, include_private):
        seen.append((product_id, project_id, include_private, ctx.requester_id))
        return {"version": project_cost.VERSION, "builds": []}

    monkeypatch.setattr(project_cost, "read", fake)
    harness.project.visibility = "private" if private_context else "category"
    harness.scope = replace(harness.scope, private_context=private_context)
    harness.run.private_context = private_context
    result = harness.port.call(harness.scope, {}, name=NAME)
    assert result["project_id"] == str(harness.scope.project_id)
    assert seen == [
        (
            harness.scope.product_id,
            harness.scope.project_id,
            private_context,
            harness.scope.requester_id,
        )
    ]
    deps, _, unverified = acl.collect_call(NAME, {}, result, NS(id=uuid4()))
    assert unverified is True and NAME in acl.CURRENT_ONLY
    assert acl.dependency("project", harness.scope.project_id) in deps
    with pytest.raises(DomainError):
        harness.port.call(harness.scope, {"build_id": str(uuid4())}, name=NAME)


def test_private_builds_and_estimates_are_left_out_unless_included(monkeypatch):
    queries = []
    build = NS(id=uuid4(), name="EVT", visibility="category", status="cancelled")

    class Recording:
        def scalars(self, query):
            queries.append(str(query.compile(dialect=postgresql.dialect())))
            return [build] if "FROM builds" in queries[-1] else []

    ctx = NS(tenant_id=uuid4(), requester_id=uuid4())
    view = project_cost.read(Recording(), ctx, uuid4(), uuid4(), include_private=False)
    builds, estimates = queries
    assert "builds.visibility = " in builds and "cost_estimates.visibility = " in estimates
    assert view["builds"] == [
        {
            "build_id": str(build.id),
            "name": "EVT",
            "status": "cancelled",  # D961b: an ended round is never shown as a live one.
            "estimate_count": 0,
            "estimate": None,
        }
    ]
    queries.clear()
    project_cost.read(Recording(), ctx, uuid4(), uuid4())
    assert not any(".visibility = " in query for query in queries)


def test_an_estimate_keeps_the_engine_figures_and_caveats(monkeypatch):
    view = {
        "id": "e1",
        "created_at": "2026-12-10T00:00:00+00:00",
        "freshness": "requires_recalculation",
        "freshness_reasons": ["cost_inputs_superseded"],
        "source_status": "current",
        "result": {
            "currency": "USD",
            "complete_in_selected_scope": False,
            "per_product_candidate": None,
            "build_candidate": None,
            "nre_candidate": "100",
            "including_amortized_nre": None,
            "known_build_subtotal": "2.2",
            "known_nre_subtotal": "100",
            "lines": [{"category": "material"}, {"category": "material"}, {"category": "nre"}],
            "issues": [
                {"code": f"c{i}", "kind": "missing", "message": "m", "path": "p"} for i in range(12)
            ],
            "sensitive_items": [{"code": "s"}],
            "notice": "not ERP actual cost",
        },
    }
    estimate = project_cost._estimate(view)
    assert estimate["freshness"] == "requires_recalculation"
    assert estimate["known_build_subtotal"] == "2.2" and estimate["currency"] == "USD"
    assert estimate["lines"] == {"material": 2, "process": 0, "nre": 1}
    assert estimate["issue_count"] == 12 and len(estimate["issues"]) == project_cost.MAX_ISSUES
    assert "path" not in estimate["issues"][0] and estimate["sensitive_count"] == 1
    assert estimate["notice"] == "not ERP actual cost"

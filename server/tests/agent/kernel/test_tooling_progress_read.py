"""D806: 小Pai reads the 开模进度 composition the page shows, through workspace.inspect."""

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
from pdos_next.domain.projects import tooling_progress
from pdos_next.errors import DomainError
from tests.agent.kernel.test_project_work_reads import harness  # noqa: F401

NAME = "project.tooling_progress.read"


def test_tooling_progress_is_a_project_kind_of_the_inspect_facade():
    registry = default_registry()
    project = NS(category_id=1, product_id=2, project_id=3, proposal_id=None, isolation="main",
                 private_context=False, artifact_ids=())
    category = NS(**{**vars(project), "product_id": None, "project_id": None})
    assert "project_tooling_progress" in available_kinds(registry, "workspace.inspect", project)
    assert "project_tooling_progress" not in available_kinds(
        registry, "workspace.inspect", category
    )
    assert unwrap_facade_request("workspace.inspect", {"kind": "project_tooling_progress"}) == (
        NAME, {}
    )
    spec = registry.get(NAME)
    assert spec.superseded_by_facade and spec.tier == "READ" and spec.taint == "trusted"


@pytest.mark.parametrize("private_context", [False, True])
def test_agent_read_is_the_page_composition_under_the_run_private_binding(
    harness, monkeypatch, private_context  # noqa: F811
):
    seen = []

    def fake(session, ctx, product_id, project_id, *, include_private):
        seen.append((product_id, project_id, include_private, ctx.requester_id))
        return {"version": "tooling-progress/v1", "project": {"id": str(project_id)},
                "summary": {"rework_count": 1}}

    monkeypatch.setattr(tooling_progress, "read", fake)
    harness.project.visibility = "private" if private_context else "category"
    harness.scope = replace(harness.scope, private_context=private_context)
    harness.run.private_context = private_context
    result = harness.port.call(harness.scope, {}, name=NAME)
    assert result["summary"]["rework_count"] == 1
    assert result["project_id"] == str(harness.scope.project_id)
    assert result["product_id"] == str(harness.scope.product_id)
    # Private tooling facts leave only when the run has private project material bound.
    assert seen == [(harness.scope.product_id, harness.scope.project_id, private_context,
                     harness.scope.requester_id)]
    deps, _, unverified = acl.collect_call(NAME, {}, result, NS(id=uuid4()))
    assert unverified is True and NAME in acl.CURRENT_ONLY
    assert acl.dependency("project", harness.scope.project_id) in deps
    with pytest.raises(DomainError):
        harness.port.call(harness.scope, {"project_id": str(uuid4())}, name=NAME)


def test_private_rows_are_left_out_unless_included():
    """Every source of the composition keeps only category-visible rows for a model egress."""
    queries = []

    class Recording:
        def scalars(self, query):
            queries.append(str(query.compile(dialect=postgresql.dialect())))
            return []

        def scalar(self, query):
            queries.append(str(query.compile(dialect=postgresql.dialect())))
            return None

    ctx = NS(tenant_id=uuid4(), category_id=uuid4())
    project = NS(id=uuid4(), current_plan_id=uuid4())
    session = Recording()
    tooling_progress._milestones(session, ctx, uuid4(), project, None, include_private=False)
    tooling_progress._molds(session, ctx, uuid4(), project, None, include_private=False)
    tooling_progress._waits(session, ctx, uuid4(), project, set(), set(), None,
                            include_private=False)
    plan, work, tooling, waits = queries
    assert "plan_revisions.visibility = " in plan
    assert "work_task_currents.visibility = " in work
    assert "tooling_currents.visibility = " in tooling
    assert "external_wait_currents.visibility = " in waits
    # The page keeps reading everything its member may see.
    queries.clear()
    tooling_progress._milestones(session, ctx, uuid4(), project, None)
    tooling_progress._waits(session, ctx, uuid4(), project, set(), set(), None)
    assert queries and not any(".visibility = " in query for query in queries)

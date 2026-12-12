"""Project review metrics consume the ordinary fixed test-result owner."""

# ruff: noqa: F811 -- imported pytest fixtures register their dependency tree.
from types import SimpleNamespace
from uuid import UUID, uuid4

import pytest
from projects.test_project_first_plan import accepted, post

from pdos_next.core.database import tenant_session
from pdos_next.core.service import Context
from pdos_next.domain.projects.governance.metrics import calculate
from pdos_next.domain.projects.governance.npi_outcomes import _domain_facts
from pdos_next.domain.projects.governance.schemas import Ref
from pdos_next.domain.projects.models import Project
from pdos_next.domain.verification.results.service import stage_projection
from pdos_next.errors import DomainError
from verification.results.fixtures import (  # noqa: F401
    accepted_work,
    capture,
    command,
    current_rows,
    known_configuration,
    launch_work,
    operational_work,
    ready_work,
    results_work,
)


def test_current_final_projection_is_read_by_fixed_project_and_version(results_work):
    work = results_work
    first, _ = capture(work, (0,))
    accepted(work.quality, command(work, "test.results.import", captured=first))
    partial = post(work.quality, command(work, "test.result.compute"))
    assert partial.status_code == 200, partial.text
    second, _ = capture(work, (1,))
    accepted(work.quality, command(work, "test.results.import", captured=second, final=True))
    result = post(work.quality, command(work, "test.result.compute"))
    assert result.status_code == 200, result.text
    result_id = UUID(result.json()["subject_id"])
    ctx = Context(work.setup.tenant, work.quality.human, work.quality.human,
                  category_id=work.setup.category)
    with tenant_session(work.setup.engine, ctx.tenant_id, actor_id=ctx.actor_id,
                        category_id=ctx.category_id, read_snapshot=True) as s:
        project = s.get(Project, UUID(work.config["project"]))
        fixed = stage_projection(s, ctx, project, result_id, 1)
        metric = calculate({"key": "evt_pass", "name": "EVT", "minimum_percent": 95}, [fixed])
        assert fixed["final"] and metric["state"] == "met" and metric["percent"] == 100
        report = {"performance_report"}
        exact = Ref(id=result_id, revision=1)
        evidence = _domain_facts(s, ctx, project, report, pinned=exact)
        assert evidence["performance_report"]["projection_id"] == str(result_id)
        assert not _domain_facts(s, ctx, project, report, pinned=exact, sample_build_id=uuid4())
        assert not _domain_facts(
            s, ctx, project, report,
            pinned=Ref(id=UUID(partial.json()["subject_id"]), revision=1),
        )
        with pytest.raises(DomainError) as stale:
            stage_projection(s, ctx, project, UUID(partial.json()["subject_id"]), 1)
        assert stale.value.code == "SOURCE_STALE"
        with pytest.raises(DomainError):
            stage_projection(s, ctx, project, result_id, 2)
        with pytest.raises(DomainError):
            stage_projection(s, ctx, SimpleNamespace(id=uuid4(), product_id=project.product_id),
                             result_id, 1)

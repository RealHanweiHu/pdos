"""D989: a closed project's change stays readable as history; writes stay refused.

The 12-12 walkthrough closed a project and then got 403 FORBIDDEN_SCOPE when opening
its change order, because the read path shared the write-only "project is active" check.
"""

# ruff: noqa: F811 - imported pytest fixtures register their dependency tree
from uuid import UUID

import pytest
from builds.start.test_transactions import import_authority
from projects.test_project_first_plan import post
from quality.execution.fixtures import (  # noqa: F401
    accepted_work,
    known_configuration,
    launch_work,
    operational_work,
    quality_work,
    ready_work,
    results_work,
)
from sqlalchemy import text
from sqlalchemy.orm import Session

from pdos_next.domain.change import controlled_owner as controlled
from pdos_next.errors import DomainError
from pdos_next.schemas.verification.contracts import Scope

from . import test_transactions as change
from .test_order_preparation_chain import order_context, session, shared_capa


def close_project(work):
    # Stand-in for a completed project.close (covered in tests/projects); only the
    # stored status matters to the change read path under test.
    with Session(work.setup.admin) as s, s.begin():
        s.execute(text("SET LOCAL session_replication_role = replica"))
        s.execute(
            text("UPDATE projects SET status = 'closed' WHERE id = :id"),
            {"id": work.config["project"]},
        )


def test_closed_project_change_stays_readable_and_refuses_writes(quality_work):
    work = quality_work
    for kind in ("duty", "qualification"):
        import_authority(
            work,
            "quality",
            kind,
            subject_id=str(work.quality.human),
            operations=["change.request.create", "change.impact.compute"],
            external_id=f"synthetic-closed-read-{work.build_id}-{kind}",
        )
    shared_capa(work)
    created_value, create_inputs = change.command(
        work, "change.request.create", {**change.create_payload(work), "visibility": "category"}
    )
    created = post(work.quality, created_value)
    assert created.status_code == 200, created.text
    change_id = create_inputs["change_id"]
    before = order_context(work, change_id)
    assert before.get("read_only") is None

    close_project(work)
    # order_context() also asserts the read wrote nothing.
    after = order_context(work, change_id)
    assert after["read_only"] == {
        "reason": "project_closed",
        "message": "项目已关闭，变更只能查看，不能继续办理。",
    }
    assert after["change"] == before["change"]
    assert after["actions"] == before["actions"]
    assert after["policy"] is None
    assert after["field_basis_options"] == [] and after["executor_options"] == []
    assert after["missing"][0] == {
        "code": "PROJECT_CLOSED",
        "detail": "项目已关闭，变更只能查看，不能继续办理。",
    }
    completion = work.quality.client.get(
        f"/v1/categories/{work.setup.category}/products/{work.setup.product}"
        "/change-execution/completion-context",
        headers=work.quality.headers,
        params={"change_id": str(change_id)},
    )
    assert completion.status_code == 200, completion.text
    assert completion.json()["change_id"] == str(change_id)
    for capability in completion.json()["capabilities"].values():
        assert capability["allowed"] is False
        assert capability["blockers"][0]["detail"] == "项目已关闭，变更只能查看，不能继续办理。"

    scope = Scope(
        tenant_id=work.setup.tenant,
        product_id=work.setup.product,
        project_id=UUID(work.config["project"]),
    )
    with session(work) as stored:
        project, _ = controlled._project(stored, work.quality.ctx, scope, read=True)
        assert project.status == "closed"
        with pytest.raises(DomainError) as refused:
            controlled._project(stored, work.quality.ctx, scope)
    assert refused.value.reason == "INVALID_STATE" and refused.value.status == 409
    assert refused.value.detail == {"project_status": "closed", "reason": "INVALID_STATE"}

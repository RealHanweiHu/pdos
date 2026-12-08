"""P258 / D858 step 2c: adopting a plan makes each plan item a task.

Tests that used to adopt a plan and then create a task per item by hand now take the tasks
the adoption made, in the shape of the task-creation receipt they used to keep."""

from uuid import UUID

from sqlalchemy import select

from pdos_next.domain.projects.work.models import WorkTaskVersion


def adopted_tasks(session, project_id, item_ids):
    """{plan item id: {"id": receipt id, "subject_id": version id, "result": {"task_id"}}}."""
    wanted = {str(item) for item in item_ids}
    rows = session.scalars(
        select(WorkTaskVersion).where(
            WorkTaskVersion.project_id == UUID(str(project_id)), WorkTaskVersion.revision == 1
        )
    ).all()
    found = {}
    for row in rows:
        ref = (row.body or {}).get("plan_task")
        if ref and ref["id"] in wanted:
            found[ref["id"]] = {
                "id": str(row.receipt_id),
                "subject_id": str(row.id),
                "subject_revision": 1,
                "result": {"task_id": str(row.task_id)},
            }
    assert set(found) == wanted, "every adopted plan item has its task"
    return found


def applied_plan(work):
    """Propose and adopt the synthetic plan for a work fixture's project (P264: moved here when
    the forecast refresh tests were retired)."""
    from projects.test_project_first_plan import accepted, application, proposal_command
    from projects.work_pg import test_workflow as flow

    from pdos_next.domain.projects.models import ProjectProductLink

    with flow.scoped(work) as session:
        link = session.scalar(
            select(ProjectProductLink).where(ProjectProductLink.project_id == work.project_id)
        )
        definition = (work.source["id"], str(link.definition_id))
    proposed = flow.send(work, proposal_command(work.setup, definition, str(work.project_id)))
    assert proposed.status_code == 200, proposed.text
    applied, _ = accepted(
        work.setup,
        application(work.setup, definition, str(work.project_id), proposed.json()["subject_id"]),
    )
    return applied

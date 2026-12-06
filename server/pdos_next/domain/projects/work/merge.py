"""One confirmed merge retains original task facts and their fixed provenance."""

from copy import deepcopy
from uuid import UUID, uuid5

from pdos_next.domain.projects.models import ProjectTask

from . import owner
from .rules import require
from .schemas import TaskRevisePayload


def proof(row):
    return {
        "task": {"id": str(row.task_id), "revision": row.revision},
        "version_id": str(row.id),
        "receipt_id": str(row.receipt_id),
        "source_basis": {
            key: deepcopy(value)
            for key, value in row.source_basis.items()
            if key != "merge_sources"
        },
    }


def prepare(s, ctx, project, before, after, payload, basis, target_row, *, consented=False):
    if payload.superseded_by is not None:
        expected = s.info.get(("work-merge-parent", payload.superseded_by.id))
        require(
            expected is not None
            and payload.superseded_by.revision == expected["revision"]
            and (payload.task.id, payload.task.revision) in expected["sources"],
            "合并来源的取消须与保留任务的具名合并在同一事务办理。",
            "FORBIDDEN_SCOPE",
            403,
        )
    if payload.action != "merge":
        return ()
    require(
        ctx.requester_id == project.owner_id, "任务合并由项目负责人确认。", "FORBIDDEN_SCOPE", 403
    )
    rows = []
    required = {item.key for item in before.outcomes if item.required}
    actual = {item.key: item for item in after.outcomes}
    links = {(link.task.id, link.source_key): link for link in payload.outcome_links}
    originals = {}
    declared = {tuple(sorted(ref.model_dump(mode="json").items())) for ref in payload.sources}
    retained = {tuple(sorted(ref.items())) for ref in target_row.sources}
    for ref in sorted(payload.merge_from, key=lambda ref: str(ref.id)):
        row, snapshot, _ = owner.task(
            s, ctx, project.product_id, ref.id, revision=ref.revision, lock=True
        )
        require(row.project_id == project.id, "合并来源须属于当前项目。", "FORBIDDEN_SCOPE", 403)
        if ctx.agent_run_id:
            from pdos_next.domain.projects.npi.automatic import require_own_unaccepted

            require_own_unaccepted(s, ctx, project, row)
        require(
            snapshot.state in {"proposed", "assigned"}
            or (consented and snapshot.state in {"accepted", "in_progress"}),
            "合并来源须保留提交记录，已开始范围须先经本人核对。",
        )
        owner.sources_current(s, ctx, project.product_id, row.source_basis)
        source_plan = row.source_basis.get("npi_plan_task")
        target_plan = target_row.source_basis.get("npi_plan_task")
        if source_plan:
            source_task = s.get(ProjectTask, UUID(source_plan["task"]["id"]))
            target_task = (
                s.get(ProjectTask, UUID(target_plan["task"]["id"])) if target_plan else None
            )
            require(
                target_task is not None
                and source_task.forecast["role"] == target_task.forecast["role"],
                "合并须保留计划负责角色，跨角色调整请先确认覆盖双方成果的新计划。",
                "VERSION_CONFLICT",
            )
        for item in snapshot.outcomes:
            link = links.get((row.task_id, item.key))
            key = link.target_key if link else item.key
            originals[(row.task_id, item.key)] = item
            if item.required:
                required.add(key)
                require(
                    key in actual and actual[key].required and actual[key].text == item.text,
                    "合并须逐项保留来源成果说明；同名不同义的成果请指定独立成果键。",
                    "MISSING_REQUIRED_EVIDENCE",
                    422,
                )
        retained.update(tuple(sorted(ref.items())) for ref in row.sources)
        rows.append(row)
    require(
        all(key in originals for key in links),
        "成果映射引用了来源任务之外的成果。",
        "VALIDATION_FAILED",
        422,
    )
    require(
        all(
            item.key in actual and actual[item.key].text == item.text
            for item in before.outcomes
            if item.required
        ),
        "保留任务的必需成果说明须保留。",
        "MISSING_REQUIRED_EVIDENCE",
        422,
    )
    require(
        required <= {item.key for item in after.outcomes if item.required},
        "保留任务须覆盖合并双方的全部必需成果。",
        "MISSING_REQUIRED_EVIDENCE",
        422,
    )
    require(retained <= declared, "合并须保留双方原件引用。", "MISSING_REQUIRED_EVIDENCE", 422)
    proofs = {item["version_id"]: item for item in basis.get("merge_sources", ())}
    for row in rows:
        proofs[str(row.id)] = proof(row)
        for item in row.source_basis.get("merge_sources", ()):
            proofs[item["version_id"]] = deepcopy(item)
    basis["merge_sources"] = sorted(proofs.values(), key=lambda item: item["version_id"])
    from .service import _merge_basis

    basis["artifacts"] = _merge_basis(basis, *(row.source_basis for row in rows))["artifacts"]
    return tuple(rows)


def finish(s, ctx, command, product, target, rows):
    from pdos_next.core.contracts import Command
    from pdos_next.core.service import execute, preview_command

    s.info[("work-merge-parent", target.task_id)] = {
        "revision": target.revision,
        "sources": {(row.task_id, row.revision) for row in rows},
        "change_request": TaskRevisePayload.model_validate(command.payload).change_request,
    }
    try:
        for row in rows:
            identity = uuid5(command.command_id, "merge:" + str(row.task_id))
            request = Command(
                command_id=identity,
                idempotency_key=str(identity),
                operation="work.task.revise",
                category_id=ctx.category_id,
                product_id=product.id,
                expected_revision=product.revision,
                source_read_set=row.reads,
                payload=TaskRevisePayload(
                    project_id=target.project_id,
                    task={"id": row.task_id, "revision": row.revision},
                    sources=row.sources,
                    reason=command.payload["reason"],
                    action="cancel",
                    superseded_by={"id": target.task_id, "revision": target.revision},
                    change_request=TaskRevisePayload.model_validate(command.payload).change_request,
                ).model_dump(mode="json"),
            )
            if ctx.agent_run_id:
                from pdos_next.domain.projects.npi.derivations import child, record

                with child(s, ctx, command, target, row, request) as proof:
                    saved = execute(s, ctx, request)
                    record(s, ctx, proof, saved)
            else:
                prepared = preview_command(s, ctx, request)
                execute(s, ctx, Command.model_validate(prepared["command"]))
    finally:
        del s.info[("work-merge-parent", target.task_id)]

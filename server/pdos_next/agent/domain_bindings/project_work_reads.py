"""Run-bound structural reads for project execution (P143), in the requester's Human snapshot.

Exposes paginated tasks, scheduled plan tasks/dependencies, external waits,
and current team staffing so 小Pai can inspect >20 items, critical-path floats, and role
ownership without raw source bodies or counterparty prose leaving their source ports.
"""

# The common model registry initializes before its domain children.
# ruff: noqa: I001
from functools import partial
from typing import Literal
from uuid import UUID

from pydantic import Field
from sqlalchemy import and_, case, func, select

from pdos_next.agent.enterprise_search.assistant_sources import human_snapshot
from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.agent.session.models import AgentRun
from pdos_next.core.models import Principal, Product
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import Context, digest, require_access
from pdos_next.domain.projects.external_wait.models import ExternalWaitCurrent, ExternalWaitVersion
from pdos_next.domain.projects.external_wait.schemas import Snapshot as WaitSnapshot
from pdos_next.domain.projects.models import (
    PlanRevision,
    ProjectTask,
    ProjectWorkPackage,
    TaskDependency,
)
from pdos_next.domain.projects.team import service as team_service
from pdos_next.domain.projects.work.models import (
    BINDING,
    WorkTaskCurrent,
    WorkTaskVersion,
)
from pdos_next.domain.projects.work.schemas import TaskSnapshot
from pdos_next.errors import DomainError

from .execution import check_run_binding
from .project_object_reads import PROJECTION, PageInput, _private_binding, _visible
from .project_scope import require_project

TaskState = Literal[
    "proposed", "assigned", "accepted", "in_progress", "submitted", "completed", "cancelled"
]


class TaskReadInput(PageInput):
    task_id: UUID | None = None
    state: TaskState | None = None
    assignee_id: UUID | None = None
    outcome_key: str | None = Field(default=None, min_length=1, max_length=120)


class PlanReadInput(PageInput):
    plan_id: UUID | None = None
    task_key: str | None = Field(default=None, min_length=1, max_length=80)


class ExternalWaitReadInput(PageInput):
    wait_id: UUID | None = None
    state: Literal["open", "closed"] | None = None
    blocking: bool | None = None


class ProjectTeamReadInput(StrictModel):
    role_key: str | None = Field(default=None, min_length=1, max_length=64)


class ProjectStatusReadInput(StrictModel):
    """No parameters: the project is the one bound to this run."""


class ToolingProgressReadInput(StrictModel):
    """No parameters: the tooling progress of the project bound to this run (D806, P232)."""


class ProjectCostReadInput(StrictModel):
    """No parameters: the formal Build cost estimates of the project bound to this run."""


ChangeFilter = Literal[
    "open", "draft", "analysis", "review", "approved", "implementing", "verifying",
    "closed", "withdrawn", "voided",
]


class ProjectChangesReadInput(StrictModel):
    """The change records of the project bound to this run (D814 ③)."""

    status: ChangeFilter | None = Field(
        default=None, description="open = 还在办理的全部，不含已关闭、已撤回、已作废；不填 = 全部"
    )


class SupplyCommitmentReadInput(StrictModel):
    build_id: UUID | None = Field(
        default=None,
        description="本项目某个 Build 的 id；省略时读本项目全部 Build（最多 10 个）",
    )


# P149: one read gives intake every Build's material names and current commitments.
MAX_SUPPLY_BUILDS = 10


SCHEMAS = {
    "work.task.read": TaskReadInput,
    "work.plan.read": PlanReadInput,
    "work.external_wait.read": ExternalWaitReadInput,
    "project.team.read": ProjectTeamReadInput,
    # Retrieval fast path: where the project stands, same source as the overview page.
    "project.status.read": ProjectStatusReadInput,
    # P149: progress intake revises an existing supplier commitment instead of a duplicate.
    "supply.commitment.read": SupplyCommitmentReadInput,
    # D806: the 开模进度 page's own composition, read as the requester.
    "project.tooling_progress.read": ToolingProgressReadInput,
    # D814 ③: the project's change records, from the rows the change page reads.
    "project.changes.read": ProjectChangesReadInput,
    # D814 ④: each Build's newest cost estimate, as the cost page computes it.
    "project.cost.read": ProjectCostReadInput,
}

PLAN_FORECAST_KEYS = (
    "start",
    "earliest_finish",
    "latest_finish",
    "critical_path",
    "total_duration_days",
)
TASK_FORECAST_KEYS = (
    "duration_days",
    "earliest_start",
    "earliest_finish",
    "latest_start",
    "latest_finish",
    "total_float_days",
    "critical",
)


def _blocked_tasks(session, ctx, product_id, project_id, rows, allow_private):
    """D878: the work page's blocked rule (`views._blocked`), limited to waits this run may read."""
    from pdos_next.domain.projects.work.views import _blocked

    found = _blocked(session, ctx, product_id, project_id, rows)
    if not found or allow_private:
        return found
    readable = set(
        session.scalars(
            select(ExternalWaitCurrent.wait_id).where(
                ExternalWaitCurrent.tenant_id == ctx.tenant_id,
                ExternalWaitCurrent.project_id == project_id,
                ExternalWaitCurrent.wait_id.in_([UUID(item["wait_id"]) for item in found.values()]),
                _visible(ExternalWaitCurrent, False),
            )
        )
    )
    return {
        task_id: wait
        for task_id, wait in found.items()
        if UUID(wait["wait_id"]) in readable
    }


def _same(left, right, fields):
    return and_(*(getattr(left, field) == getattr(right, field) for field in fields))


def _task_item(row: WorkTaskVersion, *, overdue=False, blocked=None) -> dict:
    snapshot = TaskSnapshot.model_validate(row.body)
    checked_role = None
    if row.source_basis.get("npi_plan_task"):
        checked_role = (row.source_basis["npi_plan_task"].get("task") or {}).get("role")
    return {
        "id": str(row.task_id),
        "task_id": str(row.task_id),
        "version_id": str(row.id),
        "revision": row.revision,
        "project_id": str(row.project_id),
        "record_status": row.state,
        "state": row.state,
        "title": snapshot.title,
        "assignee_id": str(snapshot.assignee_id) if snapshot.assignee_id else None,
        "recipient_id": str(snapshot.recipient_id) if snapshot.recipient_id else None,
        "outcomes": [{"key": item.key, "required": item.required} for item in snapshot.outcomes],
        "plan_task": {
            "id": str(snapshot.plan_task.id),
            "revision": snapshot.plan_task.revision,
        }
        if snapshot.plan_task
        else None,
        "checked_plan_role": checked_role,
        # D878: the page's due date, overdue and blocked facts, computed by its own rules.
        "due_at": snapshot.due_at.isoformat() if snapshot.due_at else None,
        "overdue": bool(overdue),
        "blocked": blocked,
        "g0_open_item": snapshot.g0_open_item.model_dump(mode="json")
        if snapshot.g0_open_item
        else None,
        "receipt_id": str(row.receipt_id),
        "created_at": row.created_at.isoformat(),
        "object_url": (
            f"/?area=cockpit&category={row.category_id}"
            f"&project={row.project_id}&projectView=tasks&task={row.task_id}"
        ),
    }



def _wait_item(row: ExternalWaitVersion) -> dict:
    snapshot = WaitSnapshot.model_validate(row.body)
    return {
        "id": str(row.wait_id),
        "wait_id": str(row.wait_id),
        "version_id": str(row.id),
        "revision": row.revision,
        "project_id": str(row.project_id),
        "record_status": row.state,
        "state": row.state,
        "action": row.action,
        "title": snapshot.title,
        "responsible_id": str(snapshot.responsible_id),
        "blocking": snapshot.blocking,
        "next_check_at": snapshot.next_check_at.isoformat() if snapshot.next_check_at else None,
        "original_timezone": snapshot.original_timezone,
        "milestone": snapshot.milestone.model_dump(mode="json") if snapshot.milestone else None,
        "build": snapshot.build.model_dump(mode="json") if snapshot.build else None,
        "delivery_status": snapshot.delivery.status if snapshot.delivery else None,
        "counterparty_promised_at": snapshot.counterparty_commitment.promised_at.isoformat()
        if snapshot.counterparty_commitment and snapshot.counterparty_commitment.promised_at
        else None,
        "reply_status": snapshot.reply.status if snapshot.reply else None,
        "transfer_to_id": str(snapshot.transfer.to_id) if snapshot.transfer else None,
        "receipt_id": str(row.receipt_id),
        "created_at": row.created_at.isoformat(),
        "object_url": (
            f"/?area=cockpit&category={row.category_id}"
            f"&project={row.project_id}&projectView=plan&panel=commitments"
        ),
    }


class ProjectWorkReads:
    def __init__(self, store, commands):
        self.store, self.commands = store, commands

    def call(self, scope, arguments, *, name):
        payload = tool_arguments(SCHEMAS[name], arguments)
        if (
            scope.category_id is None
            or scope.product_id is None
            or scope.project_id is None
            or scope.isolation != "main"
        ):
            raise DomainError("FORBIDDEN_SCOPE", "领域读取须绑定当前项目、型号和品类。", 403)
        with self.store.transaction(scope) as (writer_session, run):
            check_run_binding(run, scope, for_write=False)
            self.store.authority(writer_session, scope)
            if "internal" not in run.data_categories:
                raise DomainError("FORBIDDEN_SCOPE", "本运行未绑定内部业务资料出站类别。", 403)
        with human_snapshot(self.store.engine, scope) as session:
            run = session.get(AgentRun, scope.run_id)
            check_run_binding(run, scope, for_write=False)
            actor = session.get(Principal, run.requester_id)
            if actor is None or not actor.active or actor.kind != "human":
                raise DomainError("FORBIDDEN_SCOPE", "项目读取请求者已不可用。", 403)
            ctx = Context(
                run.tenant_id, run.requester_id, run.requester_id, category_id=run.category_id
            )
            product: Product = require_access(session, ctx, scope.product_id)
            project = require_project(session, ctx, scope.project_id, scope.product_id)
            private = project.visibility != "category" or product.visibility != "category"
            if private and not run.private_context:
                raise DomainError("FORBIDDEN_SCOPE", "私有项目资料未绑定本次运行。", 403)
            allow_private = (private and run.private_context) or _private_binding(run)
            result = self._dispatch(
                session, ctx, project, product, payload, name=name, allow_private=allow_private
            )
        with self.store.transaction(scope) as (writer_session, current_run):
            self.store.authority(writer_session, scope)
            check_run_binding(current_run, scope, for_write=False)
        return result

    def _dispatch(self, session, ctx, project, product, payload, *, name, allow_private):
        if name == "project.team.read":
            raw = team_service.view(session, ctx, product.id, project.id)
            members = raw["members"]
            if payload.role_key is not None:
                members = [
                    m for m in members if any(r["key"] == payload.role_key for r in m["roles"])
                ]
            return {
                "project_id": str(project.id),
                "project_revision": project.revision,
                "product_id": str(product.id),
                "team_revision": raw["revision"],
                "owner_id": raw["project"]["owner_id"],
                "vacant_roles": raw["vacant_roles"],
                "roles_without_lead": raw["roles_without_lead"],
                "members": [
                    {
                        "principal_id": m["principal_id"],
                        "name": m["name"],
                        "is_owner": m["is_owner"],
                        "roles": m["roles"],
                        "grant": m["grant"],
                        "active_person": m["active_person"],
                    }
                    for m in members
                ],
                "handover_pending_count": sum(1 for d in raw["departed"] if d["handover_pending"]),
            }
        if name == "project.status.read":
            from pdos_next.domain.projects.cockpit.status import status

            return status(session, ctx, product, project, include_private=bool(allow_private))
        if name == "project.tooling_progress.read":
            from pdos_next.domain.projects import tooling_progress

            view = tooling_progress.read(
                session, ctx, product.id, project.id, include_private=bool(allow_private)
            )
            # Top-level identities let the conversation ACL close over this project.
            return {"project_id": str(project.id), "product_id": str(product.id), **view}
        if name == "project.changes.read":
            from pdos_next.domain.change.execution import project_summary

            view = project_summary.read(
                session,
                ctx,
                product.id,
                project.id,
                status=payload.status,
                include_private=bool(allow_private),
            )
            return {"project_id": str(project.id), "product_id": str(product.id), **view}
        if name == "project.cost.read":
            from pdos_next.domain.manufacturing.cost_execution import project_cost

            view = project_cost.read(
                session, ctx, product.id, project.id, include_private=bool(allow_private)
            )
            return {"project_id": str(project.id), "product_id": str(product.id), **view}
        if name == "work.plan.read":
            return self._read_plan(session, ctx, project, product, payload, allow_private)
        if name == "work.task.read":
            return self._read_tasks(session, ctx, project, product, payload, allow_private)
        if name == "supply.commitment.read":
            return self._read_supply(session, ctx, project, product, payload, allow_private)
        return self._read_waits(session, ctx, project, product, payload, allow_private)

    def _read_supply(self, session, ctx, project, product, payload, allow_private):
        from pdos_next.domain.builds.models import Build

        query = select(Build).where(
            Build.tenant_id == ctx.tenant_id,
            Build.category_id == ctx.category_id,
            Build.product_id == product.id,
            Build.project_id == project.id,
            _visible(Build, allow_private),
        )
        if payload.build_id is not None:
            query = query.where(Build.id == payload.build_id)
        builds = list(session.scalars(
            query.order_by(Build.created_at, Build.id).limit(MAX_SUPPLY_BUILDS + 1)
        ))
        if payload.build_id is not None and not builds:
            raise DomainError("FORBIDDEN_SCOPE", "对象不在本次运行的可读出站范围。", 403)
        return {
            "project_id": str(project.id),
            "product_id": str(product.id),
            "projection": PROJECTION,
            "builds": [self._supply_build(session, ctx, product, build)
                       for build in builds[:MAX_SUPPLY_BUILDS]],
            "has_more_builds": len(builds) > MAX_SUPPLY_BUILDS,
            "kit_rule": (
                "承诺不计入库存与齐套；试点不在系统里核算库存，开工前由负责人在开工页具名确认齐套，确认时可勾选所依据的承诺。"
            ),
        }

    @staticmethod
    def _supply_build(session, ctx, product, build):
        from pdos_next.domain.builds.configurations.service import get_engineering
        from pdos_next.domain.manufacturing.supply_commitments.service import build_view

        view = build_view(session, ctx, product.id, build.id)
        try:
            _, engineering = get_engineering(
                session, ctx, product.id, build.engineering_configuration_id
            )
            names = {str(line["part_id"]): (line.get("part") or {}).get("name")
                     for line in (engineering.get("bom") or {}).get("lines") or []
                     if line.get("part_id")}
        except DomainError:
            # Names only help the model match words; without them the ids still route.
            names = {}
        items = {line["material_id"]: line["item_id"] for line in view["lines"]}
        commitments = []
        for row in view["commitments"]:
            body = row["body"]
            commitments.append({
                "commitment_id": row["commitment_id"], "revision": row["revision"],
                "state": row["state"], "material_id": row["material_id"],
                "material_name": names.get(str(row["material_id"])),
                "item_id": items.get(row["material_id"]),
                "supplier_ref": body.get("supplier_ref"), "quantity": body.get("quantity"),
                "unit": body.get("unit"), "promised_at": body.get("promised_at"),
                "text": (body.get("text") or "")[:300],
                "check_due": row["follow_up"].get("check_due"), "ai_written": row["ai_written"],
            })
        return {
            "build": {"id": view["build"]["id"], "revision": view["build"]["revision"],
                      "name": view["build"]["name"]},
            "demand_status": view["demand_status"],
            "lines": [{"name": names.get(str(line["material_id"])),
                       **{key: line[key] for key in (
                           "item_id", "material_id", "unit", "required_quantity",
                           "open_commitments")}}
                      for line in view["lines"]],
            "commitments": commitments,
            "has_more": view["has_more"],
        }

    def _read_plan(self, session, ctx, project, product, payload, allow_private):
        target_plan_id = payload.plan_id or project.current_plan_id
        if target_plan_id is None:
            return {
                "project_id": str(project.id),
                "project_revision": project.revision,
                "product_id": str(product.id),
                "projection": PROJECTION,
                "basis_status": "not_assessed",
                "plan_id": None,
                "plan_revision": None,
                "is_current": False,
                "plan_forecast": {},
                "items": [],
                "has_more": False,
                "next_cursor": None,
            }
        plan = session.scalar(
            select(PlanRevision).where(
                PlanRevision.tenant_id == ctx.tenant_id,
                PlanRevision.category_id == ctx.category_id,
                PlanRevision.product_id == product.id,
                PlanRevision.project_id == project.id,
                PlanRevision.id == target_plan_id,
                _visible(PlanRevision, allow_private),
            )
        )
        if plan is None:
            raise DomainError("FORBIDDEN_SCOPE", "对象不在本次运行的可读出站范围。", 403)
        query = (
            select(ProjectTask, ProjectWorkPackage.discipline)
            .join(
                ProjectWorkPackage,
                (ProjectWorkPackage.tenant_id == ProjectTask.tenant_id)
                & (ProjectWorkPackage.product_id == ProjectTask.product_id)
                & (ProjectWorkPackage.project_id == ProjectTask.project_id)
                & (ProjectWorkPackage.plan_id == ProjectTask.plan_id)
                & (ProjectWorkPackage.id == ProjectTask.work_package_id),
            )
            .where(
                ProjectTask.tenant_id == ctx.tenant_id,
                ProjectTask.product_id == product.id,
                ProjectTask.project_id == project.id,
                ProjectTask.plan_id == plan.id,
            )
        )
        if payload.task_key is not None:
            query = query.where(ProjectTask.key == payload.task_key)
        if payload.cursor is not None:
            query = query.where(ProjectTask.id > payload.cursor)
        rows = list(session.execute(query.order_by(ProjectTask.id).limit(payload.page_size + 1)))
        page = rows[: payload.page_size]
        task_ids = [task.id for task, _ in page]
        deps: dict[UUID, list[str]] = {tid: [] for tid in task_ids}
        if task_ids:
            for dep in session.scalars(
                select(TaskDependency)
                .where(
                    TaskDependency.tenant_id == ctx.tenant_id,
                    TaskDependency.product_id == product.id,
                    TaskDependency.project_id == project.id,
                    TaskDependency.plan_id == plan.id,
                    TaskDependency.task_id.in_(task_ids),
                )
                .order_by(TaskDependency.predecessor_id)
            ):
                deps[dep.task_id].append(str(dep.predecessor_id))
        # D881 (P264): for the current plan, dates come from the tasks the items became, as on
        # the task page; an item without a task, and an older plan version, keep the plan's own.
        is_current = plan.id == project.current_plan_id
        became, computed = {}, None
        if is_current:
            from pdos_next.domain.projects.work.forecast import current_forecast, dates_by_plan_key

            became = dates_by_plan_key(session, ctx, project)
            computed = current_forecast(session, ctx, project)
        items = []
        for task, discipline in page:
            stored = {
                k: task.forecast[k] for k in TASK_FORECAST_KEYS if k in (task.forecast or {})
            }
            dates = (became.get(task.key) or {}).get("forecast")
            if dates is not None:
                stored.update(
                    {
                        k: dates[k]
                        for k in (
                            "earliest_start",
                            "latest_start",
                            "earliest_finish",
                            "latest_finish",
                            "critical",
                        )
                    }
                )
                stored.pop("total_float_days", None)
            items.append(
                {
                    "id": str(task.id),
                    "key": task.key,
                    "title": task.title,
                    "discipline": discipline,
                    "predecessor_ids": deps[task.id],
                    "forecast": stored,
                    **(
                        {"task_id": dates["task_id"], "date_basis": "task"}
                        if dates is not None
                        else {"date_basis": "plan"}
                    ),
                }
            )
        plan_forecast = {
            k: plan.forecast[k] for k in PLAN_FORECAST_KEYS if k in (plan.forecast or {})
        }
        if computed is not None and computed["status"] != "no_tasks":
            plan_forecast.update(
                earliest_finish=computed["finish"]["earliest"],
                latest_finish=computed["finish"]["latest"],
                critical_path=sorted(
                    key for key, value in became.items() if value["forecast"].get("critical")
                ),
            )
            plan_forecast.pop("total_duration_days", None)
        return {
            "project_id": str(project.id),
            "project_revision": project.revision,
            "product_id": str(product.id),
            "projection": PROJECTION,
            "basis_status": "not_assessed",
            "plan_id": str(plan.id),
            "plan_revision": plan.revision,
            "is_current": is_current,
            "plan_forecast": plan_forecast,
            "items": items,
            "has_more": len(rows) > payload.page_size,
            "next_cursor": items[-1]["id"] if len(rows) > payload.page_size else None,
        }

    def _read_tasks(self, session, ctx, project, product, payload, allow_private):
        from pdos_next.domain.projects.work.effective_due import OVERDUE_STATES, due_at

        current, version = WorkTaskCurrent, WorkTaskVersion
        overdue = case(
            (
                and_(
                    current.state.in_(OVERDUE_STATES),
                    due_at(version) < func.transaction_timestamp(),
                ),
                True,
            ),
            else_=False,
        )
        query = (
            select(version, overdue.label("overdue"))
            .select_from(current)
            .join(
                version,
                and_(
                    _same(current, version, (*BINDING, "task_id", "revision", "state")),
                    current.version_id == version.id,
                ),
            )
            .where(
                current.tenant_id == ctx.tenant_id,
                current.category_id == ctx.category_id,
                current.product_id == product.id,
                current.project_id == project.id,
                _visible(current, allow_private),
            )
        )
        if payload.task_id is not None:
            query = query.where(current.task_id == payload.task_id)
        if payload.state is not None:
            query = query.where(current.state == payload.state)
        if payload.assignee_id is not None:
            query = query.where(version.body["assignee_id"].astext == str(payload.assignee_id))
        if payload.outcome_key is not None:
            query = query.where(version.body["outcomes"].contains([{"key": payload.outcome_key}]))
        # D878: the whole filtered count, so "how many tasks" is not counted page by page.
        total = session.scalar(select(func.count()).select_from(query.subquery()))
        if payload.cursor is not None:
            query = query.where(current.task_id > payload.cursor)
        rows = list(session.execute(query.order_by(current.task_id).limit(payload.page_size + 1)))
        if payload.task_id is not None and not rows:
            raise DomainError("FORBIDDEN_SCOPE", "对象不在本次运行的可读出站范围。", 403)
        page = rows[: payload.page_size]
        blocked = _blocked_tasks(
            session, ctx, product.id, project.id, [row[0] for row in page], allow_private
        )
        items = [
            _task_item(row[0], overdue=row[1], blocked=blocked.get(str(row[0].task_id)))
            for row in page
        ]
        return {
            "project_id": str(project.id),
            "product_id": str(product.id),
            "projection": PROJECTION,
            "basis_status": "not_assessed",
            "total_records": total,
            "items": items,
            "has_more": len(rows) > payload.page_size,
            "next_cursor": items[-1]["id"] if len(rows) > payload.page_size else None,
        }

    def _read_waits(self, session, ctx, project, product, payload, allow_private):
        current, version = ExternalWaitCurrent, ExternalWaitVersion
        query = (
            select(version)
            .select_from(current)
            .join(
                version,
                and_(
                    _same(current, version, (*BINDING, "wait_id", "revision", "state")),
                    current.version_id == version.id,
                ),
            )
            .where(
                current.tenant_id == ctx.tenant_id,
                current.category_id == ctx.category_id,
                current.product_id == product.id,
                current.project_id == project.id,
                _visible(current, allow_private),
            )
        )
        if payload.wait_id is not None:
            query = query.where(current.wait_id == payload.wait_id)
        if payload.state is not None:
            query = query.where(current.state == payload.state)
        if payload.blocking is not None:
            query = query.where(
                version.body["blocking"].astext == ("true" if payload.blocking else "false")
            )
        if payload.cursor is not None:
            query = query.where(current.wait_id > payload.cursor)
        rows = list(session.scalars(query.order_by(current.wait_id).limit(payload.page_size + 1)))
        if payload.wait_id is not None and not rows:
            raise DomainError("FORBIDDEN_SCOPE", "对象不在本次运行的可读出站范围。", 403)
        items = [_wait_item(row) for row in rows[: payload.page_size]]
        return {
            "project_id": str(project.id),
            "product_id": str(product.id),
            "projection": PROJECTION,
            "basis_status": "not_assessed",
            "items": items,
            "has_more": len(rows) > payload.page_size,
            "next_cursor": items[-1]["id"] if len(rows) > payload.page_size else None,
        }

    def restore(self, scope, arguments, previous, *, name):
        result = self.call(scope, arguments, name=name)
        if digest(result) != digest(previous):
            raise DomainError("SOURCE_STALE", "对象当前版本或读取范围已变化，请重新读取。")
        return result

    def handlers(self):
        return {name: partial(self.call, name=name) for name in SCHEMAS}

    def restores(self):
        return {name: partial(self.restore, name=name) for name in SCHEMAS}

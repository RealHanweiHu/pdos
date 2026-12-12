"""One live rule projection for directory and project views, including personal scope."""

from collections import defaultdict
from dataclasses import replace
from itertools import batched

from sqlalchemy import select, text, tuple_
from sqlalchemy.orm import Session

from pdos_next.core.database import require_context, tenant_session
from pdos_next.core.models import Product
from pdos_next.core.request_proof import batch_read
from pdos_next.domain.categories.products.definitions import definition_parts
from pdos_next.domain.categories.products.models import DefinitionRevision
from pdos_next.domain.projects.models import PlanProposal, PlanRevision, Project, ProjectProductLink
from pdos_next.domain.projects.service import _definition, _project

from .models import GovernanceEvent
from .rules import health
from .service import _view, events_by_project, overdue_tasks_by_project, view


def _empty_summary():
    from pdos_next.domain.projects.cockpit.rules import exit_outcomes

    return {
        "current_stage": None,
        "stages": [],
        "health": health(gate_state="UNKNOWN", overdue=0, pending=False, adopted=False),
        "gate_state": "UNKNOWN",
        "next_gate_name": None,
        "timeline": None,
        "completed": False,
        "exit_conditions": [],
        "exit_outcomes": exit_outcomes({}),
        "review_pending": False,
    }


def _project_summary(data):
    from pdos_next.domain.projects.cockpit.rules import exit_outcomes

    return {
        key: data[key] for key in ("current_stage", "stages", "health", "timeline", "completed")
    } | {
        "gate_state": data["gate"]["state"],
        "next_gate_name": data["current_stage"]["name"] + "出口" if data["current_stage"] else None,
        # The current stage's exit conditions as rule results only (state per check),
        # so cross-project comparison reads the same facts as the gate (D76, P61-3).
        "exit_conditions": [
            {"key": check["key"], "label": check["label"], "state": check["state"]}
            for check in data["gate"]["checks"]
        ],
        "exit_outcomes": exit_outcomes(data),
        "review_pending": bool(data["gate"].get("review_current")),
    }


def _group_summaries(s, ctx, projects):
    if not s.info.get("read_snapshot") or len(projects) == 1:
        return {
            p.id: _project_summary(view(s, ctx, p.product_id, p.id, summary_only=True))
            for p in projects
        }
    result = {}
    for group in batched(projects, 32):
        pairs = [(p.product_id, p.id) for p in group]
        ids = [p.id for p in group]
        # The outer personal session and this category session have different RLS scopes.
        # Re-read the exact project/product pairs here before using their links or plans.
        linked = defaultdict(list)
        for project, link in s.execute(
            select(Project, ProjectProductLink)
            .join(ProjectProductLink, ProjectProductLink.project_id == Project.id)
            .where(
                Project.tenant_id == ctx.tenant_id,
                tuple_(Project.product_id, Project.id).in_(pairs),
            )
        ):
            linked[project.id].append((project, link))
        unique = [items[0] for items in linked.values() if len(items) == 1]
        definition_ids = {link.definition_id for _, link in unique}
        batch_read(s, Product, [p.product_id for p, _ in unique])
        batch_read(s, DefinitionRevision, definition_ids)
        parts = definition_parts(s, ctx, definition_ids)
        plans = batch_read(s, PlanRevision, [p.current_plan_id for p, _ in unique])
        batch_read(s, PlanProposal, [plan.proposal_id for plan in plans.values() if plan])
        rows = events_by_project(s, ctx, ids)
        late = overdue_tasks_by_project(s, ctx, pairs)
        for pid, identity in pairs:
            if len(linked[identity]) == 1:
                project, link = linked[identity][0]
                _, definition = _definition(
                    s,
                    ctx,
                    pid,
                    link.definition_id,
                    link.definition_revision,
                    parts=parts[link.definition_id],
                )
                root = project, link, definition
            else:
                # Preserve the original row selection and denial if a root is missing or ambiguous.
                root = _project(s, ctx, pid, identity)
            data = _view(
                s,
                ctx,
                pid,
                root,
                summary_only=True,
                rows=rows[identity],
                late_tasks=late.get(identity, []),
            )
            result[identity] = _project_summary(data)
    return result


def summaries_batch(s, ctx, projects, *, present_ids=None):
    """Project governance summaries for many projects using one savepoint per category."""
    if not projects:
        return {}
    if present_ids is None:
        present_ids = set(
            s.scalars(
                select(GovernanceEvent.project_id)
                .where(
                    GovernanceEvent.tenant_id == ctx.tenant_id,
                    GovernanceEvent.project_id.in_([p.id for p in projects]),
                )
                .distinct()
            )
        )
    results = {}
    by_category: dict = {}
    for project in projects:
        if project.id not in present_ids:
            results[project.id] = _empty_summary()
        else:
            by_category.setdefault(project.category_id, []).append(project)
    if not by_category:
        return results
    if ctx.category_id is not None:
        for group in by_category.values():
            results.update(_group_summaries(s, ctx, group))
        return results
    require_context(s, ctx)
    for category_id, group in by_category.items():
        scoped = replace(ctx, category_id=category_id)
        if s.info.get("read_snapshot"):
            # Share one savepoint and identity map across all projects in the same category.
            with Session(bind=s.connection(), join_transaction_mode="create_savepoint") as reading:
                reading.execute(
                    text("SELECT set_config('pdos.category_id', :category, true)"),
                    {"category": str(category_id)},
                )
                reading.info.update(
                    read_snapshot=True,
                    scope=(ctx.tenant_id, ctx.actor_id, ctx.requester_id, category_id),
                )
                results.update(_group_summaries(reading, scoped, group))
        else:
            with tenant_session(
                s.get_bind(),
                ctx.tenant_id,
                actor_id=ctx.actor_id,
                requester_id=ctx.requester_id,
                category_id=category_id,
                read_snapshot=True,
            ) as reading:
                results.update(_group_summaries(reading, scoped, group))
    return results


def summary(s, ctx, project, *, has_events=None):
    present = (
        has_events
        if has_events is not None
        else bool(
            s.scalar(
                select(GovernanceEvent.id)
                .where(
                    GovernanceEvent.tenant_id == ctx.tenant_id,
                    GovernanceEvent.project_id == project.id,
                )
                .limit(1)
            )
        )
    )
    if not present:
        return _empty_summary()
    return summaries_batch(s, ctx, [project], present_ids={project.id})[project.id]

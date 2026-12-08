"""开模进度 · 项目级只读汇总（D806 B3，确认稿 P232）。

One view of a project's tooling work, composed from facts the project already holds:
plan tasks and the work tasks that carry them out, tooling records with their tool-trial
rounds, and the external waits on the mold maker. Nothing here decides, previews or
writes, and nothing is estimated: a figure with no recorded fact behind it is ``None``.

The page reads everything its member may see. 小Pai reads the same composition with
``include_private=False`` unless its run has private project material bound (D806):
then only category-visible plans, tasks, tooling, trials, builds and waits take part.
"""

import re
from uuid import UUID

from sqlalchemy import select, true

from pdos_next.core.models import Principal, now
from pdos_next.core.service import require_access
from pdos_next.domain.builds.models import Build
from pdos_next.domain.manufacturing.tool_trials.models import (
    ToolingCurrent,
    ToolingVersion,
    ToolTrialVersion,
)
from pdos_next.domain.manufacturing.tool_trials.provenance import latest_disposition
from pdos_next.domain.manufacturing.tool_trials.service import tooling_status
from pdos_next.domain.projects.external_wait import owner as wait_owner
from pdos_next.domain.projects.external_wait.models import (
    ExternalWaitCurrent,
    ExternalWaitVersion,
)
from pdos_next.domain.projects.models import PlanRevision, ProjectTask
from pdos_next.domain.projects.work import owner
from pdos_next.domain.projects.work.models import (
    WorkTaskCurrent,
    WorkTaskVersion,
)

VERSION = "tooling-progress/v1"
# Which headline step a framework outcome stands for. 发包 is the hand-over to the mold
# maker: the award where a framework names one, otherwise the release of tooling data.
STEP_OF = {
    "mold_supplier_award": "award",
    "tooling_release": "award",
    "tooling_3d_freeze": "award",
    "mold_t0_samples": "t0",
    "mold_t1_samples": "t1",
}
MOLD_OUTCOMES = frozenset({*STEP_OF, "mold_design_review", "tool_trial_inspection"})
MOLD_STAGES = frozenset({"tooling", "tool_trial"})
MOLD_WORDS = ("模具", "开模", "试模", "修模", "模厂", "模流")
# "T0"/"T1"… as a round name, not part of a part number such as "ST12" or "T100".
_ROUND = re.compile(r"(?<![A-Za-z0-9])T\s?([0-9])(?![A-Za-z0-9])", re.IGNORECASE)
STEPS = ("award", "t0", "t1")


def _shown(model, include_private):
    """Row security decides what a member reads; a model egress also needs category scope."""
    return true() if include_private else model.visibility == "category"


def mold_text(*texts):
    """Whether free text names tooling work. Used only to group rows for reading."""
    return any(
        isinstance(text, str) and (any(word in text for word in MOLD_WORDS) or _ROUND.search(text))
        for text in texts
    )


def round_step(label):
    """``t0`` / ``t1`` for a trial round named that way, else ``None``."""
    found = _ROUND.search(label or "")
    return {"0": "t0", "1": "t1"}.get(found.group(1)) if found else None


def task_step(outcome_keys, title):
    for key in outcome_keys:
        if key in STEP_OF:
            return STEP_OF[key]
    return round_step(title)


def _iso(value):
    return value.isoformat() if value is not None else None


def _milestones(s, ctx, pid, project, names, include_private=True):
    plan_shown = project.current_plan_id is not None and (
        include_private
        or s.scalar(
            select(PlanRevision.id).where(
                PlanRevision.tenant_id == ctx.tenant_id,
                PlanRevision.id == project.current_plan_id,
                PlanRevision.visibility == "category",
            )
        )
        is not None
    )
    planned = (
        list(
            s.scalars(
                select(ProjectTask)
                .where(
                    ProjectTask.tenant_id == ctx.tenant_id,
                    ProjectTask.product_id == pid,
                    ProjectTask.project_id == project.id,
                    ProjectTask.plan_id == project.current_plan_id,
                )
                .order_by(ProjectTask.key)
            )
        )
        if plan_shown
        else []
    )
    work = list(
        s.scalars(
            select(WorkTaskVersion)
            .join(
                WorkTaskCurrent,
                (WorkTaskCurrent.tenant_id == WorkTaskVersion.tenant_id)
                & (WorkTaskCurrent.version_id == WorkTaskVersion.id),
            )
            .where(
                WorkTaskCurrent.tenant_id == ctx.tenant_id,
                WorkTaskCurrent.product_id == pid,
                WorkTaskCurrent.project_id == project.id,
                _shown(WorkTaskCurrent, include_private),
            )
            .order_by(WorkTaskCurrent.created_at, WorkTaskCurrent.id)
        )
    )
    def carried(row):
        # Only the rows shown are checked against their fixed digest and command group.
        body = owner.retained(s, ctx, pid, row).body
        review, submission = body.get("review") or {}, body.get("submission") or {}
        return {
            "id": str(row.task_id),
            "state": row.state,
            "assignee": names(body.get("assignee_id")),
            # D853: the task's own due date (internal promises are gone).
            "promised_at": body.get("due_at"),
            "submitted_at": (submission.get("time") or {}).get("actual_at"),
            "accepted_at": (review.get("time") or {}).get("actual_at")
            if review.get("decision") == "accepted"
            else None,
        }

    by_plan = {}
    for row in work:
        if row.state == "cancelled":
            continue
        reference = (row.body.get("plan_task") or {}).get("id")
        if reference:
            by_plan[reference] = row
    rows, used = [], set()
    # P264 / D859 part 3 (D881): a step's dates are those of the task its plan item became,
    # computed from the tasks as on the task page; the plan's own dates only without a task.
    from pdos_next.domain.projects.work.forecast import dates_by_plan_key

    computed = dates_by_plan_key(s, ctx, project) if planned else {}
    for task in planned:
        forecast = task.forecast or {}
        dates = (computed.get(task.key) or {}).get("planned") or forecast
        keys = list(forecast.get("outcome_keys") or ())
        stage = forecast.get("primary_stage") or forecast.get("stage")
        if not (
            MOLD_OUTCOMES.intersection(keys) or stage in MOLD_STAGES or mold_text(task.title)
        ):
            continue
        actual = by_plan.get(str(task.id))
        if actual is not None:
            used.add(actual.task_id)
        rows.append({
            "id": str(task.id),
            "key": task.key,
            "title": task.title,
            "stage": stage,
            "step": task_step(keys, task.title),
            "outcome_keys": keys,
            "planned_start": dates.get("latest_start"),
            "planned_finish": dates.get("latest_finish"),
            "task": carried(actual) if actual is not None else None,
        })
    rows.sort(
        key=lambda row: (row["planned_finish"] is None, row["planned_finish"] or "", row["key"])
    )
    # A task someone created by hand for the mold maker belongs here too.
    for row in work:
        title = row.body.get("title")
        if row.task_id in used or row.state == "cancelled" or row.body.get("plan_task"):
            continue
        if not mold_text(title):
            continue
        rows.append({
            "id": None,
            "key": None,
            "title": title,
            "stage": None,
            "step": round_step(title),
            "outcome_keys": [],
            "planned_start": None,
            "planned_finish": None,
            "task": carried(row),
        })
    return rows


def _molds(s, ctx, pid, project, names, include_private=True):
    tooling = list(
        s.scalars(
            select(ToolingVersion)
            .join(
                ToolingCurrent,
                (ToolingCurrent.tenant_id == ToolingVersion.tenant_id)
                & (ToolingCurrent.version_id == ToolingVersion.id),
            )
            .where(
                ToolingVersion.tenant_id == ctx.tenant_id,
                ToolingVersion.product_id == pid,
                ToolingVersion.project_id == project.id,
                _shown(ToolingCurrent, include_private),
            )
            .order_by(ToolingVersion.created_at, ToolingVersion.id)
        )
    )
    if not tooling:
        return [], set()
    trials = list(
        s.scalars(
            select(ToolTrialVersion)
            .where(
                ToolTrialVersion.tenant_id == ctx.tenant_id,
                ToolTrialVersion.product_id == pid,
                ToolTrialVersion.project_id == project.id,
                ToolTrialVersion.tooling_id.in_([row.record_id for row in tooling]),
                _shown(ToolTrialVersion, include_private),
            )
            .order_by(ToolTrialVersion.created_at, ToolTrialVersion.id)
        )
    )
    builds = (
        {
            row.id: row.name
            for row in s.scalars(
                select(Build).where(
                    Build.tenant_id == ctx.tenant_id,
                    Build.product_id == pid,
                    Build.id.in_({trial.build_id for trial in trials}),
                    _shown(Build, include_private),
                )
            )
        }
        if trials
        else {}
    )
    # Each round shows the tooling version it used, not the tooling's current one.
    used = (
        {
            (row.record_id, row.revision): row.body.get("version")
            for row in s.scalars(
                select(ToolingVersion).where(
                    ToolingVersion.tenant_id == ctx.tenant_id,
                    ToolingVersion.product_id == pid,
                    ToolingVersion.record_id.in_({trial.tooling_id for trial in trials}),
                )
            )
        }
        if trials
        else {}
    )
    molds = []
    for row in tooling:
        rounds = []
        for trial in (item for item in trials if item.tooling_id == row.record_id):
            body = trial.body["trial"]
            action = latest_disposition(s, trial)
            rounds.append({
                "id": str(trial.record_id),
                "round": body["round"],
                "step": round_step(body["round"]),
                "purpose": body["purpose"],
                "issues": list(body.get("issues") or ()),
                "corrective_actions": list(body.get("corrective_actions") or ()),
                "tooling_version": used.get((trial.tooling_id, trial.tooling_revision)),
                "build": {"id": str(trial.build_id), "name": builds.get(trial.build_id)},
                "recorded_at": trial.created_at.isoformat(),
                "recorded_by": names(trial.actor_id),
                # P95 补充确认: only the named disposition says whether the round is accepted.
                "result": tooling_status(
                    (action.input_snapshot or {}).get("outcome") if action else None
                ),
            })
        molds.append({
            "id": str(row.record_id),
            "revision": row.revision,
            **{key: row.body.get(key) for key in ("part", "version", "supplier_ref", "cavities")},
            "rounds": rounds,
            # 每多一轮试模记一次修模（P232）。
            "rework_count": max(0, len(rounds) - 1),
            "version_changes": row.revision - 1,
        })
    return molds, {trial.build_id for trial in trials}


def _waits(s, ctx, pid, project, milestone_ids, build_ids, names, include_private=True):
    rows, others, at = [], 0, now()
    for row in s.scalars(
        select(ExternalWaitVersion)
        .join(
            ExternalWaitCurrent,
            (ExternalWaitCurrent.tenant_id == ExternalWaitVersion.tenant_id)
            & (ExternalWaitCurrent.version_id == ExternalWaitVersion.id),
        )
        .where(
            ExternalWaitCurrent.tenant_id == ctx.tenant_id,
            ExternalWaitCurrent.category_id == ctx.category_id,
            ExternalWaitCurrent.product_id == pid,
            ExternalWaitCurrent.project_id == project.id,
            _shown(ExternalWaitCurrent, include_private),
        )
        .order_by(ExternalWaitCurrent.created_at, ExternalWaitCurrent.id)
    ):
        wait = wait_owner.retained(s, ctx, pid, row)
        if wait.milestone and str(wait.milestone.id) in milestone_ids:
            matched = "milestone"
        elif wait.build and wait.build.id in build_ids:
            matched = "build"
        elif mold_text(wait.title, wait.target, wait.request_content):
            matched = "text"
        else:
            others += wait.state == "open"
            continue
        promise = wait.counterparty_commitment
        rows.append({
            "id": str(wait.wait_id),
            "revision": wait.revision,
            "state": wait.state,
            "title": wait.title,
            "target": wait.target,
            "blocking": wait.blocking,
            "matched_by": matched,
            "responsible": names(wait.responsible_id),
            "initiated_at": _iso(wait.initiation.at) if wait.initiation else None,
            "promised_at": _iso(promise.promised_at) if promise else None,
            "promise_due": bool(
                wait.state == "open" and promise and promise.promised_at
                and promise.promised_at < at
            ),
            "replied_at": _iso(wait.reply.at) if wait.reply else None,
            "reply_status": wait.reply.status if wait.reply else None,
            "next_check_at": _iso(wait.next_check_at),
            "closed_at": _iso(wait.last_closure.recorded_at)
            if wait.state == "closed" and wait.last_closure
            else None,
        })
    return rows, others


def _stages(s, ctx, project):
    from pdos_next.domain.projects.governance import service as governance

    rows = governance.events(s, ctx, project.id)
    body = governance.effective_state(s, project, rows)
    position, stages = body["position"], []
    for index, stage in enumerate(body["stages"]):
        stages.append({
            "key": stage.get("key"),
            "name": stage.get("name"),
            "node": stage.get("node"),
            "status": "passed" if index < position else "current" if index == position
            else "upcoming",
            "passed_at": next(
                (
                    row.created_at.isoformat()
                    for row in reversed(rows)
                    if row.operation == "work.stage.decide"
                    and not getattr(row, "withdrawal_receipt_id", None)
                    and row.review.get("stage_id") == stage.get("id")
                    and row.review.get("outcome") == "approved"
                ),
                None,
            ),
        })
    return stages


def summarize(milestones, molds, waits):
    """Five headline facts. A recorded fact wins over a plan date; nothing is estimated."""
    steps = {}
    for step in STEPS:
        # ``at`` is when it happened, ``planned`` when the plan expects it.
        fact = {"at": None, "basis": None, "planned": None, "state": None}
        if step == "award":
            started = sorted(
                wait["initiated_at"] for wait in waits if wait["initiated_at"]
            )
            if started:
                fact.update(at=started[0], basis="wait")
        else:
            rounds = sorted(
                item["recorded_at"]
                for mold in molds for item in mold["rounds"] if item["step"] == step
            )
            if rounds:
                fact.update(at=rounds[0], basis="trial")
        for row in milestones:
            if row["step"] != step:
                continue
            task = row["task"] or {}
            if fact["at"] is None and task.get("accepted_at"):
                fact.update(at=task["accepted_at"], basis="task")
            if fact["planned"] is None:
                fact["planned"] = task.get("promised_at") or row["planned_finish"]
                fact["state"] = task.get("state")
        steps[step] = fact
    arriving = min(
        (wait for wait in waits if wait["state"] == "open" and wait["promised_at"]),
        key=lambda wait: wait["promised_at"],
        default=None,
    )
    return {
        **steps,
        "rework_count": sum(mold["rework_count"] for mold in molds) if molds else None,
        "trial_rounds": sum(len(mold["rounds"]) for mold in molds) if molds else None,
        "expected_arrival": arriving["promised_at"] if arriving else None,
        "arrival_overdue": bool(arriving and arriving["promise_due"]),
    }


def read(s, ctx, pid, project_id, *, include_private=True):
    require_access(s, ctx, pid)
    project = owner.project(s, ctx, pid, project_id)
    people = {}

    def names(identity):
        if identity is None:
            return None
        identity = identity if isinstance(identity, UUID) else UUID(str(identity))
        if identity not in people:
            person = s.get(Principal, identity)
            people[identity] = person.name if person is not None else None
        return {"id": str(identity), "name": people[identity]}

    stages = _stages(s, ctx, project)
    stage_names = {stage["key"]: stage["name"] for stage in stages}
    milestones = _milestones(s, ctx, pid, project, names, include_private)
    for row in milestones:
        row["stage_name"] = stage_names.get(row["stage"])
    molds, build_ids = _molds(s, ctx, pid, project, names, include_private)
    waits, other_waits = _waits(
        s, ctx, pid, project, {row["id"] for row in milestones if row["id"]}, build_ids, names,
        include_private,
    )
    return {
        "version": VERSION,
        "project": {"id": str(project.id), "name": project.name},
        "as_of": now().isoformat(),
        "summary": summarize(milestones, molds, waits),
        "stages": [stage for stage in stages if stage["key"] in MOLD_STAGES],
        "milestones": milestones,
        "molds": molds,
        "waits": waits,
        "other_open_waits": other_waits,
    }

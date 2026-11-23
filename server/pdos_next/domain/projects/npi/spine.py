"""Zero-LLM deterministic NPI plan compiler (确认稿 P153).

Compiles a category's published Framework (`stages`, `outcomes`, `task_blueprints`),
product `Definition` attributes, G0 open items, historical category durations, and
tenant factory calendar into a 100% deterministic, check-passing NPI plan draft.
"""

from datetime import UTC, datetime
from graphlib import TopologicalSorter

from .rules import (
    MINUTES_PER_WORKDAY,
    Framework,
    PlanBasis,
    Source,
    TaskBasis,
    applicable,
    applicable_blueprints,
    attributes,
    path_for,
)


def compile_standard_plan(
    *,
    framework_id,
    framework_revision: int,
    framework_doc: dict,
    definition: dict,
    force_full: bool = False,
    waived_keys: set[str] | frozenset[str] = frozenset(),
    g0_open_items: list[dict] = (),
    historical_durations: dict | None = None,
    start_at: datetime | None = None,
    allow_human_estimate: bool = True,
) -> dict:
    """Compile schedule tasks + PlanBasis guaranteed to satisfy npi.rules.check."""
    fw = Framework.model_validate(framework_doc)
    facts = attributes(definition, fw)
    path = path_for(facts, force_full=force_full, extra_path_fields=fw.extra_path_fields)
    stages, outcomes, _metrics = applicable(fw, facts, path)
    waived = set(waived_keys)
    active_outcomes = [o for o in outcomes if o.key not in waived]
    blueprints = applicable_blueprints(fw, facts, path, waived)
    historical = historical_durations or {}

    def fw_source(outcome_key: str) -> Source:
        return Source(
            kind="framework_outcome",
            id=framework_id,
            revision=framework_revision,
            key=outcome_key,
        )

    def def_source() -> Source:
        return Source(
            kind="definition",
            id=definition["id"],
            revision=definition["revision"],
        )

    # Build per-stage task nodes
    tasks_by_key: dict[str, dict] = {}
    basis_by_key: dict[str, TaskBasis] = {}
    stage_task_keys: dict[str, list[str]] = {s.key: [] for s in stages}

    for bp in blueprints:
        sources = (
            tuple(fw_source(ok) for ok in bp.outcome_keys) if bp.outcome_keys else (def_source(),)
        )
        # Prefer category historical durations when sample_count >= 3, else framework blueprint days
        hist = next(
            (
                historical[ok]
                for ok in bp.outcome_keys
                if ok in historical and historical[ok].get("sample_count", 0) >= 3
            ),
            None,
        )
        if hist:
            min_m, max_m = hist["min_minutes"], hist["max_minutes"]
            est_src = "category_historical"
        else:
            min_m = bp.min_days * MINUTES_PER_WORKDAY
            max_m = bp.max_days * MINUTES_PER_WORKDAY
            est_src = "framework_blueprint"
        tasks_by_key[bp.key] = {
            "key": bp.key,
            "title": bp.title,
            "discipline": bp.discipline,
            "depends_on": list(bp.depends_on),
            "duration_min_minutes": min_m,
            "duration_max_minutes": max_m,
            "estimate_source": est_src,
        }
        basis_by_key[bp.key] = TaskBasis(
            role=bp.role,
            stage=bp.stage,
            deliverable=bp.deliverable,
            outcome_keys=bp.outcome_keys,
            sources=sources,
        )
        stage_task_keys[bp.stage].append(bp.key)

    # Synthesize deterministic tasks for any active outcome not yet covered by its accountable role
    owner_covered = {
        ok
        for entry in basis_by_key.values()
        for ok in entry.outcome_keys
        if any(o.key == ok and o.role == entry.role for o in active_outcomes)
    }
    for outcome in active_outcomes:
        if outcome.key in owner_covered:
            continue
        tkey = f"deliver_{outcome.key}"
        idx = 1
        while tkey in tasks_by_key or tkey in stage_task_keys:
            idx += 1
            tkey = f"deliver_{outcome.key}_{idx}"
        hist = historical.get(outcome.key)
        if hist and hist.get("sample_count", 0) >= 1:
            min_m, max_m = hist["min_minutes"], hist["max_minutes"]
            est_src = "category_historical"
        elif allow_human_estimate:
            min_m, max_m = 3 * MINUTES_PER_WORKDAY, 5 * MINUTES_PER_WORKDAY
            est_src = "human_estimate"
        else:
            min_m, max_m, est_src = None, None, None
        tasks_by_key[tkey] = {
            "key": tkey,
            "title": outcome.name,
            "discipline": "npi",
            "depends_on": [],
            "duration_min_minutes": min_m,
            "duration_max_minutes": max_m,
            "estimate_source": est_src,
        }
        basis_by_key[tkey] = TaskBasis(
            role=outcome.role,
            stage=outcome.stage,
            deliverable=f"完成并交付阶段成果：{outcome.name}",
            outcome_keys=(outcome.key,),
            sources=(fw_source(outcome.key),),
        )
        stage_task_keys[outcome.stage].append(tkey)

    # Append deterministic G0 open items into planning stage
    for index, item in enumerate(g0_open_items, start=1):
        tkey = f"g0_followup_{index}"
        while tkey in tasks_by_key:
            index += 1
            tkey = f"g0_followup_{index}"
        tasks_by_key[tkey] = {
            "key": tkey,
            "title": f"G0 遗留闭环：{item['title']}"[:200],
            "discipline": "npi",
            "depends_on": [],
            "duration_min_minutes": 1 * MINUTES_PER_WORKDAY if allow_human_estimate else None,
            "duration_max_minutes": 3 * MINUTES_PER_WORKDAY if allow_human_estimate else None,
            "estimate_source": "human_estimate" if allow_human_estimate else None,
        }
        basis_by_key[tkey] = TaskBasis(
            role="project_manager",
            stage="planning",
            deliverable=(item.get("note") or item["title"])[:500],
            outcome_keys=(),
            sources=(Source(kind="g0_open_item", id=item["id"], revision=1),),
        )
        stage_task_keys["planning"].insert(0, tkey)

    # Ensure every stage has at least 1 task (if a custom stage had 0 unwaived outcomes/blueprints)
    for stage in stages:
        if not stage_task_keys[stage.key]:
            tkey = f"stage_gate_prep_{stage.key}"
            tasks_by_key[tkey] = {
                "key": tkey,
                "title": f"{stage.name}阶段核查准备",
                "discipline": "npi",
                "depends_on": [],
                "duration_min_minutes": 1 * MINUTES_PER_WORKDAY if allow_human_estimate else None,
                "duration_max_minutes": 2 * MINUTES_PER_WORKDAY if allow_human_estimate else None,
                "estimate_source": "human_estimate" if allow_human_estimate else None,
            }
            basis_by_key[tkey] = TaskBasis(
                role="project_manager",
                stage=stage.key,
                deliverable=f"完成{stage.name}阶段核对材料准备",
                outcome_keys=(),
                sources=(def_source(),),
            )
            stage_task_keys[stage.key].append(tkey)

    # Connect stages sequentially and converge sinks per stage for 100% milestone coverage
    milestones: dict[str, str] = {}
    prev_milestone: str | None = None
    for stage in stages:
        s_keys = stage_task_keys[stage.key]
        s_set = set(s_keys)
        if prev_milestone is not None:
            for k in s_keys:
                intra_preds = [d for d in tasks_by_key[k]["depends_on"] if d in s_set]
                if not intra_preds and prev_milestone not in tasks_by_key[k]["depends_on"]:
                    tasks_by_key[k]["depends_on"].append(prev_milestone)
        # Find intra-stage sinks (tasks in s_set that no other task in s_set depends on)
        depended_in_stage = {
            dep for k in s_keys for dep in tasks_by_key[k]["depends_on"] if dep in s_set
        }
        sinks = [k for k in s_keys if k not in depended_in_stage]
        gate_task = sinks[-1]
        for other_sink in sinks[:-1]:
            if other_sink not in tasks_by_key[gate_task]["depends_on"]:
                tasks_by_key[gate_task]["depends_on"].append(other_sink)
        milestones[stage.key] = gate_task
        prev_milestone = gate_task

    # Also ensure no cross-stage dangling sink outside final stage milestone
    final_milestone = milestones[stages[-1].key]
    all_depended = {dep for t in tasks_by_key.values() for dep in t["depends_on"]}
    for k in list(tasks_by_key):
        if k != final_milestone and k not in all_depended:
            tasks_by_key[final_milestone]["depends_on"].append(k)

    ordered_keys = list(
        TopologicalSorter({k: set(v["depends_on"]) for k, v in tasks_by_key.items()}).static_order()
    )
    plan_basis = PlanBasis(
        framework_id=framework_id,
        framework_revision=framework_revision,
        tasks={k: basis_by_key[k] for k in ordered_keys},
        milestones=milestones,
    )
    anchor = (start_at or datetime.now(UTC)).replace(second=0, microsecond=0)
    return {
        "activation_mode": fw.activation_mode,
        "path": path,
        "start_utc": anchor.isoformat(),
        "tasks": [tasks_by_key[k] for k in ordered_keys],
        "npi": plan_basis.model_dump(mode="json"),
    }

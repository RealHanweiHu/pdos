"""Project task display metadata from the exact checked plan and its dependency DAG."""

from graphlib import TopologicalSorter


def fixed(proposal):
    npi = proposal.input_snapshot.get("npi")
    if not npi:
        return {}
    raw_stages = npi["checked"].get("stages") or [
        {"key": item["stage"]} for item in npi["checked"].get("outcomes", ())
    ]
    stage_order = list(dict.fromkeys(stage["key"] for stage in raw_stages))
    stage_rank = {key: index for index, key in enumerate(stage_order)}
    stage_for = {outcome["key"]: outcome["stage"] for outcome in npi["checked"]["outcomes"]}
    tasks = npi["basis"]["tasks"]
    milestones = npi["basis"].get("milestones", {})
    graph = {task["key"]: task["depends_on"] for task in proposal.forecast["tasks"]}
    stages = {
        key: (
            ({task["stage"]} if task.get("stage") in stage_rank else set())
            | {stage_for[outcome] for outcome in task["outcome_keys"] if outcome in stage_for}
        )
        for key, task in tasks.items()
    }
    for stage_key, milestone_task in milestones.items():
        if stage_key in stage_rank and milestone_task in stages:
            stages[milestone_task].add(stage_key)
    for key in reversed(tuple(TopologicalSorter(graph).static_order())):
        for parent in graph[key]:
            stages[parent].update(stages[key])
    return {
        key: task
        | {
            "stage_keys": sorted(stages[key]),
            "primary_stage": min(
                stages[key],
                key=lambda sk: stage_rank.get(sk, len(stage_order)),
                default=stage_order[0] if stage_order else None,
            ),
            "resolved_assignee_id": npi["checked"]["assignments"][key],
        }
        for key, task in tasks.items()
    }

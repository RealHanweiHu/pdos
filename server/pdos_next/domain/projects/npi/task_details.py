"""Project task display metadata from the exact checked plan and its dependency DAG."""

from graphlib import TopologicalSorter


def fixed(proposal):
    npi = proposal.input_snapshot.get("npi")
    if not npi:
        return {}
    stage_for = {outcome["key"]: outcome["stage"] for outcome in npi["checked"]["outcomes"]}
    tasks = npi["basis"]["tasks"]
    graph = {task["key"]: task["depends_on"] for task in proposal.forecast["tasks"]}
    stages = {
        key: {stage_for[outcome] for outcome in task["outcome_keys"]} for key, task in tasks.items()
    }
    for key in reversed(tuple(TopologicalSorter(graph).static_order())):
        for parent in graph[key]:
            stages[parent].update(stages[key])
    return {
        key: task
        | {
            "stage_keys": sorted(stages[key]),
            "resolved_assignee_id": npi["checked"]["assignments"][key],
        }
        for key, task in tasks.items()
    }

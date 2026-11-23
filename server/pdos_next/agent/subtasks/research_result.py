"""User-visible research evidence is copied from actual tool results, never model counts."""

from copy import deepcopy

from pdos_next.errors import DomainError


def attach(output, tool_results):
    result = deepcopy(output)
    body = result.get("result")
    if not isinstance(body, dict):
        return result
    body.pop("research", None)
    jobs, failed = {}, []
    fields = ("job_id", "status", "ledger", "coverage", "failures", "snapshots")
    for tool in tool_results:
        if tool.get("tool") != "research.fanout" or tool.get("tier") != "READ":
            continue
        value = tool.get("value", {})
        if "error" in value:
            error = value["error"]
            failed.append(
                {
                    "status": "unavailable",
                    "ledger": [],
                    "coverage": [],
                    "snapshots": [],
                    "failures": [
                        {
                            "reason": error.get("code", "SOURCE_UNAVAILABLE"),
                            "message": error.get("message", "研究未完成。"),
                        }
                    ],
                }
            )
            continue
        job = {key: deepcopy(value[key]) for key in fields}
        previous = jobs.get(job["job_id"])
        if previous is not None and previous != job:
            raise DomainError("SOURCE_UNAVAILABLE", "同一研究作业的实际台账不一致。")
        jobs[job["job_id"]] = job
    actual = [*jobs.values(), *failed]
    if actual:
        body["research"] = {
            "version": 1,
            "jobs": actual,
            "source_count": len({row["id"] for job in actual for row in job["snapshots"]}),
            "row_count": len({row["row_id"] for job in actual for row in job["ledger"]}),
        }
        if result.get("status") == "completed" and any(
            job["status"] != "completed" for job in actual
        ):
            result["status"] = "partial"
            note = "研究仍有未读取来源或失败，请核对研究来源与覆盖。"
            result["unfinished"] = [*result.get("unfinished", []), note]
    return result


def retained(session, run):
    """The owner can still read completed public sources after a personal run stops."""
    from sqlalchemy import select

    from pdos_next.agent.session.models import AgentToolCall

    if (
        run.state not in {"failed", "partial"}
        or run.reverted_at
        or run.category_id
        or run.product_id
        or run.proposal_id
        or run.project_id
        or run.private_context
        or run.customer_identities
        or run.read_sources
    ):
        return None
    calls = session.scalars(select(AgentToolCall.result).where(
        AgentToolCall.tenant_id == run.tenant_id, AgentToolCall.run_id == run.id,
        AgentToolCall.tool == "research.fanout", AgentToolCall.state == "completed",
        AgentToolCall.error_code.is_(None), AgentToolCall.receipt_id.is_(None),
        AgentToolCall.execution_binding["isolation"].astext == "main",
    ).order_by(AgentToolCall.id))
    result = attach({"result": {}}, (
        {"tool": "research.fanout", "tier": "READ", "value": value} for value in calls
    ))
    return result["result"].get("research")

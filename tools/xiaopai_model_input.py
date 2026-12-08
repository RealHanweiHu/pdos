"""What one 小Pai run actually sent to the model, turn by turn, decoded from Temporal history (W19).

The run trace (``tools/xiaopai_trace.py``) is content-free. When a problem needs the
words themselves, this command reads the run's workflow history and, for every
``xiaopai.model`` node, prints:

- the loop messages the node received (envelope, assistant turns, tool results) exactly
  as recorded in the Activity input, and the assistant reply from the Activity result;
- the fixed prefix by identity: model version, prompt version and digests, tool
  definitions digest and loaded skills from the model call ledger, and the tools
  disclosed so far. The system prompt text is the frozen text of that prompt version
  (``--system`` prints it from the catalog).

Messages hold the requester's own conversation and tool results. This is a local
developer tool: output goes to the terminal, or to ``--out`` with owner-only
permissions; never into the repository or evidence folders. Credentials, tokens and
signed URLs never enter graph state (AGENTS.md non-negotiable 6), so none are shown.

    server/.venv/bin/python tools/xiaopai_model_input.py \
        --runtime .local/personal-preview/runtime.json --run <run-id> [--turn 2] [--system]

The Temporal address comes from ``.local/agent-runtime/environment.json`` with
``--runtime``, or from ``--temporal ADDRESS --namespace NS`` and ``--database-url``.
"""

import argparse
import asyncio
import json
import os
import sys
from pathlib import Path
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]


def _connect_database(arguments):
    from sqlalchemy import create_engine

    sys.path[:0] = [str(ROOT / "tools"), str(ROOT / "server")]
    if arguments.database_url:
        return create_engine(arguments.database_url)
    import local_environment as local

    local.STATE = Path(arguments.runtime).resolve()
    environment = local.environment(local.verified(local.read_state()))
    return create_engine(environment.get("TEST_ADMIN_DATABASE_URL")
                         or environment["TEST_DATABASE_URL"])


def _temporal_target(arguments):
    if arguments.temporal:
        return arguments.temporal, arguments.namespace
    shared = json.loads((ROOT / ".local/agent-runtime/environment.json").read_text())
    status_file = Path(arguments.runtime).resolve().parent / "status.json"
    namespace = arguments.namespace or json.loads(status_file.read_text())["namespace"]
    return f"127.0.0.1:{shared['temporal_port']}", namespace


def _ledger(engine, run_id):
    """The run row and its main-loop model calls, oldest first (identities only)."""
    from sqlalchemy import text

    with engine.connect() as connection:
        connection.execute(text("set transaction read only"))
        run = connection.execute(text(
            "select tenant_id, versions from agent_runs where id = :id"), {"id": run_id}).one()
        calls = connection.execute(text("""
            select id, state, created_at, execution_binding
            from agent_tool_calls
            where run_id = :id and tool = 'model'
              and coalesce(execution_binding->>'isolation', 'main') = 'main'
            order by created_at, id"""), {"id": run_id}).all()
        connection.rollback()
    return run, calls


async def _model_turns(address, namespace, workflow):
    """(input state, result) of every xiaopai.model Activity, across continue-as-new runs."""
    from temporalio.client import Client
    from temporalio.converter import DataConverter

    client = await Client.connect(address, namespace=namespace)
    converter = DataConverter.default
    executions = [e async for e in client.list_workflows(f'WorkflowId="{workflow}"')]
    executions.sort(key=lambda e: e.start_time)
    turns = []
    for execution in executions:
        history = await client.get_workflow_handle(
            execution.id, run_id=execution.run_id).fetch_history()
        scheduled = {}
        for event in history.events:
            if event.HasField("activity_task_scheduled_event_attributes"):
                attributes = event.activity_task_scheduled_event_attributes
                if attributes.activity_type.name == "xiaopai.model":
                    values = await converter.decode(attributes.input.payloads)
                    scheduled[event.event_id] = values[0]["args"][0]
            elif event.HasField("activity_task_completed_event_attributes"):
                attributes = event.activity_task_completed_event_attributes
                state = scheduled.pop(attributes.scheduled_event_id, None)
                if state is not None:
                    values = await converter.decode(attributes.result.payloads)
                    turns.append((state, values[0] if values else None))
        turns.extend((state, None) for state in scheduled.values())  # still running or failed
    return turns


def _reply(result):
    """The assistant message the node produced, from the node's state update."""
    if not isinstance(result, dict):
        return None
    update = result.get("result", result)
    if isinstance(update, dict):
        messages = update.get("messages")
        if isinstance(messages, list) and messages and isinstance(messages[-1], dict):
            return messages[-1]
        if update.get("output"):
            return {"role": "assistant", "output": update["output"]}
    return None


def build(engine, address, namespace, run_id):
    from pdos_next.workflows.graph_runtime import workflow_id

    run, calls = _ledger(engine, run_id)
    turns = asyncio.run(_model_turns(address, namespace, workflow_id(run.tenant_id, run_id)))
    prompts = (run.versions or {}).get("prompt_identities", {})
    out = []
    for index, (state, result) in enumerate(turns):
        call = calls[index] if index < len(calls) else None
        binding = call.execution_binding if call else {}
        out.append({
            "turn": index + 1,
            "model_call_id": str(call.id) if call else None,
            "call_state": call.state if call else None,
            "fixed_prefix": {
                "model_version": binding.get("model_version"),
                "prompt_version": (prompts.get("main") or {}).get("version"),
                "prompt_digest": binding.get("prompt_digest"),
                "tool_definitions_digest": binding.get("tool_definitions_digest"),
                "loaded_skills": [
                    f"{s.get('key')}@{s.get('version')}" for s in binding.get("loaded_skills") or []
                    if isinstance(s, dict)
                ],
                "disclosed_tools": list(state.get("disclosed_order") or []),
            },
            "messages": state.get("messages") or [],
            "reply": _reply(result),
        })
    return out


def _render(turns, selected=None, system_text=None):
    lines = []
    if system_text:
        lines += ["# 系统提示词（该版本的冻结文本）", system_text, ""]
    for turn in turns:
        if selected and turn["turn"] != selected:
            continue
        prefix = turn["fixed_prefix"]
        call = turn["model_call_id"] or "（账本无对应调用）"
        lines.append(f"## 第 {turn['turn']} 次模型调用  {call}  {turn['call_state'] or ''}")
        lines.append(f"模型 {prefix['model_version']}  提示词 {prefix['prompt_version']} "
                     f"({(prefix['prompt_digest'] or '')[:12]})  工具定义 "
                     f"{(prefix['tool_definitions_digest'] or '')[:12]}")
        if prefix["loaded_skills"]:
            lines.append("技能 " + ", ".join(prefix["loaded_skills"]))
        if prefix["disclosed_tools"]:
            lines.append("已披露工具 " + ", ".join(map(str, prefix["disclosed_tools"])))
        for number, message in enumerate(turn["messages"], 1):
            role = message.get("role")
            extra = ""
            if message.get("tool_calls"):
                extra = "  调用 " + ", ".join(
                    str((c.get("function") or c).get("name")) for c in message["tool_calls"]
                    if isinstance(c, dict))
            if message.get("tool_call_id"):
                extra = f"  (回应 {message['tool_call_id']})"
            lines.append(f"\n--- 消息 {number} · {role}{extra}")
            content = message.get("content")
            lines.append(content if isinstance(content, str)
                         else json.dumps(content, ensure_ascii=False, indent=2))
        if turn["reply"]:
            lines.append("\n--- 模型回复")
            lines.append(json.dumps(turn["reply"], ensure_ascii=False, indent=2))
        lines.append("")
    return "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    where = parser.add_mutually_exclusive_group(required=True)
    where.add_argument("--runtime")
    where.add_argument("--database-url")
    parser.add_argument("--temporal", help="host:port; default from the local agent runtime")
    parser.add_argument("--namespace")
    parser.add_argument("--run", type=UUID, required=True)
    parser.add_argument("--turn", type=int, help="only this model call (1-based)")
    parser.add_argument("--system", action="store_true", help="also print the system prompt")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--out", help="write here (owner-only) instead of the terminal")
    arguments = parser.parse_args(argv)
    if arguments.database_url and not arguments.temporal:
        parser.error("--database-url needs --temporal and --namespace")
    engine = _connect_database(arguments)
    address, namespace = _temporal_target(arguments)
    turns = build(engine, address, namespace, arguments.run)
    system_text = None
    if arguments.system and turns:
        from pdos_next.agent.kernel.prompts import PromptCatalog

        version = turns[0]["fixed_prefix"]["prompt_version"]
        system_text = PromptCatalog().version(version).content if version else None
    if arguments.json:
        text = json.dumps({"turns": [t for t in turns if not arguments.turn
                                     or t["turn"] == arguments.turn],
                           "system": system_text}, ensure_ascii=False, indent=2, default=str)
    else:
        text = _render(turns, arguments.turn, system_text)
    if arguments.out:
        path = Path(arguments.out)
        path.write_text(text + "\n")
        os.chmod(path, 0o600)
        print(f"wrote {path} ({len(turns)} model calls)")
    else:
        print(text)


if __name__ == "__main__":
    main()

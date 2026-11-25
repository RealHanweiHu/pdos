"""What each refused tool call told the model, read back from the workflow history.

A call refused while it runs leaves no tool-call row; its error goes back to the model as
the call's answer and is kept only in the Temporal history (D687 round 4: PD-01's task
start was refused and the reason was lost with the test's Temporal server). The real-model
runner reads it here before that server shuts down.
"""

import base64
import json
import re

_DATA = re.compile(r'"data":\s*"([^"]*)"')


def refusals(histories, call_ids):
    """``{call_id: {code, message, detail, ...}}`` for the given calls, first answer wins."""
    wanted, found = set(call_ids), {}

    def walk(value, call=None):
        if isinstance(value, str) and value[:1] in "{[":
            try:
                value = json.loads(value)
            except ValueError:
                return
        if isinstance(value, dict):
            # A tool message names its call beside the content: {"tool_call_id", "content"};
            # a batch of answers is keyed by the call id itself.
            owner = value.get("tool_call_id")
            call = owner if owner in wanted else call
            for key, child in value.items():
                if (key == "error" and call and call not in found and isinstance(child, dict)
                        and "code" in child):
                    found[call] = {name: child[name] for name in
                                   ("code", "message", "detail", "recovery") if name in child}
                walk(child, key if key in wanted else call)
        elif isinstance(value, list):
            for child in value:
                walk(child, call)

    for history in histories:
        for raw in _DATA.findall(history.to_json()):
            try:
                walk(json.loads(base64.b64decode(raw)))
            except ValueError:
                continue
    return found


async def histories(client, workflow):
    """Every execution of one workflow id (a long run continues as new)."""
    found = []
    async for execution in client.list_workflows(f'WorkflowId="{workflow}"'):
        handle = client.get_workflow_handle(execution.id, run_id=execution.run_id)
        found.append((execution.start_time, await handle.fetch_history()))
    return [history for _, history in sorted(found, key=lambda item: item[0])]

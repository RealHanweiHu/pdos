"""Inspect server-projected context on the native model wire in offline tests."""

import json


def wire_context(messages):
    """Read the two server-owned parts of the native run envelope."""
    parts = {}
    for message in messages:
        if message.get("role") != "user":
            continue
        header = message["content"].partition("\n")[0]
        if not header.startswith("{"):
            continue
        value = json.loads(header)
        kind = value.get("type")
        if kind in ("run_context", "run_envelope") and value.get("source") == "server":
            assert kind not in parts
            parts[kind] = value["context"]
    fixed, dynamic = parts["run_context"], parts["run_envelope"]
    assert not fixed.keys() & dynamic.keys()
    return {**fixed, **dynamic}

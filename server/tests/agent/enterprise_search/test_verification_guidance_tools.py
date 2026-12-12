"""W22 D949: the verification action's guidance names only tools the model can call."""

import re
from uuid import UUID

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.enterprise_search.verification_actions import context_value

# ASCII lookarounds: \b does not separate a tool name from adjacent Chinese text.
_TOOL = re.compile(r"(?<![a-z_.])[a-z_]+(?:\.[a-z_]+)+(?![a-z_.])")


def _rules():
    sample = str(UUID(int=1))
    configuration = {"id": sample, "revision": 1}
    action = {
        "selection": {
            **configuration,
            "product_id": sample,
            "project_id": sample,
            "engineering_configuration": configuration,
            "manufacturing_configuration": configuration,
        },
        "request_id": sample,
        "build_name": "Synthetic build",
        "citation_ids": [],
    }
    return context_value(action)["draft_rules"]


def test_every_tool_the_guidance_names_is_disclosed_or_the_prepared_command():
    disclosed = {tool["name"] for tool in default_registry().definitions(facade_primitives=True)}
    named = {name for rule in _rules() for name in _TOOL.findall(rule)}
    # The candidate's own command is named so the model prepares it; it is not a tool call.
    assert named - disclosed <= {"verification.preparation.record"}, named - disclosed
    assert "workspace.inspect" in named

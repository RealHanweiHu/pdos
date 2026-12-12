"""Compare the verification action's own guidance with production tool disclosure."""
from uuid import UUID

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.enterprise_search.verification_actions import context_value

sample_id = str(UUID(int=1))
configuration = {"id": sample_id, "revision": 1}
action = {
    "selection": {
        **configuration,
        "product_id": sample_id,
        "project_id": sample_id,
        "engineering_configuration": configuration,
        "manufacturing_configuration": configuration,
    },
    "request_id": sample_id,
    "build_name": "Synthetic build",
    "citation_ids": [],
}
rules = context_value(action)["draft_rules"]
tool_names = {tool["name"] for tool in default_registry().definitions(facade_primitives=True)}
legacy_tool = "assistant.materials.read"
print("Action guidance names legacy tool:", any(legacy_tool in rule for rule in rules))
print("Legacy tool disclosed:", legacy_tool in tool_names)
print("workspace.inspect disclosed:", "workspace.inspect" in tool_names)
assert all(legacy_tool not in rule or legacy_tool in tool_names for rule in rules), (
    "Verification guidance names a tool absent from this prompt's disclosure."
)

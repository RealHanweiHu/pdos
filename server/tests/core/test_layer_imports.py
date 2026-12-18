"""The domain and core layers do not grow new imports of the agent layer (D889).

Business facts and commands live in `domain` and `core`; 小Pai (`agent`) calls them, not the
other way round. Today the arrow also points back: helpers such as `require_project` and
`check_command` live under `agent` and are imported by domain services, and the shared command
bus in `core/service.py` imports agent modules. These ceilings only go down. A new reverse
import fails here: put the helper in the domain or core layer instead, or lower the debt
elsewhere first. When a move lands, lower the ceiling.

12-08 (D889): the run records (`agent/session/models.py` and its three helpers) moved to
`core.agent_records`, `core.kernel_row`, `core.execution_schema`, `core.stream_notifications`,
and `require_project` to `domain.projects.scope`; the old names re-export them for agent code.
Kept on purpose: `agent.domain_bindings.execution` (小Pai's write authority: policy, skill
qualification, disclosure). The command bus must call it, and inverting it into a hook would add
indirection to the security path without changing behaviour. Three `domain/my_work` files still
use the old path because another session had them open; repoint them when next touched.

12-18 (P290): the command bus asks one agent function whether a confirmed card still holds
(`domain_candidates.check_confirmed`) instead of importing each candidate check: core 41 -> 39.
"""

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2] / "pdos_next"
AGENT = "pdos_next.agent"
# 12-07 review: 130 and 35; 12-08 before the move 131 and 45; after it 86 and 41; 12-18 core 39.
CEILING = {"domain": 84, "core": 39}


def reverse_imports(layer):
    found = []
    for path in sorted((ROOT / layer).rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom):
                modules = [node.module or ""]
            elif isinstance(node, ast.Import):
                modules = [alias.name for alias in node.names]
            else:
                continue
            found += [
                f"{path.relative_to(ROOT)}:{node.lineno} {module}"
                for module in modules
                if module == AGENT or module.startswith(AGENT + ".")
            ]
    return found


@pytest.mark.parametrize("layer", sorted(CEILING))
def test_reverse_imports_of_the_agent_layer_do_not_grow(layer):
    found = reverse_imports(layer)
    assert len(found) <= CEILING[layer], (
        f"{layer} imports the agent layer {len(found)} times (ceiling {CEILING[layer]}). "
        "Put the helper in domain/core instead of importing it from agent."
    )
    if len(found) < CEILING[layer]:
        pytest.fail(f"{layer} is down to {len(found)}: lower CEILING to keep the gain")

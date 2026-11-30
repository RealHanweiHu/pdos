"""P188 (D745): the main loop allows the tool calls its loaded skills declare, up to 96.

Round 9 of the rfq_extraction qualification set stopped A1 with 9 verified rows unregistered:
one Claim per call met the default 40-call allowance and the 12-turn limit together.
Scripted host; no provider, no database.
"""

from types import SimpleNamespace
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.graph import (
    SKILL_TOOL_CEILING,
    AgentKernel,
    Budget,
    skill_tool_allowance,
)
from pdos_next.agent.kernel.skills import SkillCatalog
from pdos_next.agent.kernel.types import ModelTurn, ToolCall
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host, final, scope
from tests.agent.kernel.test_graph_final_turn import read

RFQ = "rfq_extraction"  # Declares tool_calls: 96.


def run(host, budget, *, preload=(), **kwargs):
    return pure_graph.execute(
        AgentKernel(host, default_registry(), budget=budget), scope(**kwargs),
        goal="Synthetic question", checkpointer=InMemorySaver(), preload=preload,
        execution_key="skill-tool-allowance",
    )


def test_a_loaded_skill_that_declares_more_calls_raises_the_main_allowance():
    host = Host([read("a"), read("b"), final()])
    result = run(host, Budget(model_turns=5, tool_calls=1), preload=(RFQ,))
    assert result["output"]["status"] == "completed"
    assert result["output"]["result"]["tool_count"] == 2
    # Without the skill the second call comes on the answer-only turn and does not run.
    plain = Host([read("a"), read("b"), final()])
    result = run(plain, Budget(model_turns=5, tool_calls=1))
    assert result["output"]["status"] == "partial"
    assert len(result["output"]["result"]["actions"]) == 1


def test_isolated_children_keep_their_own_allowance():
    host = Host([read("a"), read("b"), final()])
    result = run(host, Budget(model_turns=5, tool_calls=1), preload=(RFQ,), isolation="research")
    assert result["output"]["summary"].startswith("运行预算已用完") and len(host.prefixes) == 1


def test_dynamic_rfq_load_reports_the_new_allowance_and_prepares_48_row_claims():
    extract_id = str(uuid4())
    load = ToolCall(id="load", name="skill.load", arguments={"name": RFQ})
    claims = tuple(ToolCall(id=f"claim-{i}", name="evidence.claim.record", arguments={
        "extraction_ref": {"call_id": extract_id, "row_index": i},
    }) for i in range(48))
    host = Host([ModelTurn(calls=(load,)), ModelTurn(calls=claims), final()])
    result = run(host, Budget())
    progress = [e for e in host.events if e["type"] == "working_state_updated"]
    assert [e["remaining_budget"]["tool_calls"] for e in progress] == [95, 47]
    assert result["output"]["status"] == "completed" and result["turns"] == 3
    assert [row["value"]["candidate"] for row in result["tool_results"][1:]] == [
        call.arguments for call in claims
    ]


def skill(budget):
    return SimpleNamespace(metadata={} if budget is None else {"budget": budget})


@pytest.mark.parametrize(
    "declared, allowed",
    [
        ([None], 40),
        ([{"tool_calls": "40（条目补丁可批量）"}], 40),  # Text stays advisory.
        ([{"tool_calls": 12}], 40),  # A lower declaration does not tighten.
        ([{"tool_calls": True}], 40),
        ([{"tool_calls": 60}], 60),
        ([{"tool_calls": 500}], SKILL_TOOL_CEILING),
        ([{"tool_calls": 12}, {"tool_calls": 96}, {"tool_calls": "x"}], 96),
    ],
)
def test_the_allowance_is_the_largest_integer_declaration_under_the_ceiling(declared, allowed):
    assert skill_tool_allowance(40, [skill(budget) for budget in declared]) == allowed


def test_only_rfq_extraction_declares_more_than_the_default_today():
    # P188 says no other skill's runs change; a new raise belongs in its own decision.
    catalog = SkillCatalog()
    raised = {entry["key"] for entry in catalog.index
              if skill_tool_allowance(40, [catalog.configuration(entry["key"])]) > 40}
    assert raised == {RFQ}

"""Pure graph: a candidate waits for an actual server adoption witness.

How a wait is released by a committed reference, in any order and never twice, is
tested on the plugin hooks in ``test_plugin_graph_waits``.
"""

from copy import deepcopy
from uuid import uuid4

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.kernel.graph import AgentKernel, VerifiedResolution
from pdos_next.agent.kernel.registry import ToolRegistry, ToolSpec
from pdos_next.agent.kernel.types import ModelTurn, RunScope, ToolCall
from pdos_next.errors import DomainError
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host, final


class CategoryHost(Host):
    def __init__(self, scope, *, count=1, question=False):
        calls = tuple(ToolCall(id=f"category-{i}", name="category.create", arguments={})
                      for i in range(count))
        turns = [ModelTurn(calls=calls, ledger_call_id=uuid4())]
        if question:
            turns.append(ModelTurn(structured={
                "status": "needs_input", "summary": "Next question", "result": {},
                "unfinished": [], "questions": [
                    {"id": "next", "question": "Continue?", "why": "Direction", "options": []},
                ],
            }))
        turns.append(final())
        super().__init__(turns)
        self.candidates = [{
            "event_id": str(uuid4()), "requires_human": True,
            "payload": {"prepared_by_run_id": str(scope.run_id),
                        "candidate_digest": f"{i + 1:064x}"},
        } for i in range(count)]
        self.contexts = 0

    def context(self, *args):
        self.contexts += 1
        return super().context(*args)

    def prepare(self, scope, spec, arguments, intent):
        self.prepared.append((spec.name, intent))
        return deepcopy(self.candidates[len(self.prepared) - 1])


def fixture(*, count=1, question=False):
    scope = RunScope(*(uuid4() for _ in range(5)), category_id=None)
    host = CategoryHost(scope, count=count, question=question)
    from pdos_next.agent.domain_bindings.category_adoption import CategoryResolution
    from pdos_next.agent.domain_bindings.category_interview import CategoryInterview

    registry = ToolRegistry([ToolSpec(
        "category.create", "Synthetic candidate", {"type": "object"}, {}, "write", "T1",
        "category.create", resolution_kind="category_adoption",
    )], resolution_verifiers={"category_adoption": CategoryResolution()},
        skill_hooks={"category_framing": CategoryInterview()})
    return scope, host, AgentKernel(host, registry, catalog=SkillCatalog()), InMemorySaver()


def start(scope, kernel, saver):
    return pure_graph.execute(kernel, scope, goal="Synthetic category", checkpointer=saver,
                          preload=("category_framing",))


def test_loading_framing_in_chat_explains_directory_lookup_before_preparing_the_candidate():
    from pdos_next.agent.domain_bindings.tools import default_registry

    scope, host, _, saver = fixture()
    host.turns = iter([
        ModelTurn(calls=(ToolCall(id="load", name="skill.load",
                                  arguments={"name": "category_framing"}),),
                  ledger_call_id=uuid4()),
        ModelTurn(calls=(ToolCall(id="directory", name="workspace.inspect",
                                  arguments={"kind": "categories"}),)),
        ModelTurn(calls=(ToolCall(id="draft", name="category.create", arguments={
            "key": "commuter-pump", "name": "便携自行车打气泵", "purpose": "国内通勤骑手随车补气",
        }),), ledger_call_id=uuid4()),
    ])
    state = pure_graph.execute(AgentKernel(host, default_registry()), scope,
                               goal="请按我说的起草随车电动打气泵品类，先不要正式创建。",
                               checkpointer=saver)
    assert "品类查重读取品类目录" in str(host.captured_model_messages[1])
    assert state["__interrupt__"][0].value["type"] == "category_adoption"
    assert len(host.prepared) == 1 and not host.writes


@pytest.mark.parametrize(("entry", "brief", "asked"), [
    ("引导创建品类", "我想开发 sup pump", True),
    ("创建品类", "SUP 充气泵", True),
    ("创建品类并调研竞品", "SUP 充气泵", True),
    ("创建品类", "只做个人自用的电动 SUP 泵，不含手动泵或附件", False),
    ("创建品类", "SUP pump，先按假设直接起草", False),
])
def test_guide_resolves_unstated_scope_before_candidate(entry, brief, asked):
    scope, host, kernel, saver = fixture()
    args = {"key": "sup-pump", "name": "SUP 充气泵", "groups": {"knowledge": [
        {"kind": "boundary", "content": {"definition": "桨板本体和附件充气",
                                         "includes": ["桨板本体", "附件"]}},
    ]}}
    draft = ModelTurn(calls=(ToolCall(id="draft", name="category.create", arguments=args),),
                      ledger_call_id=uuid4())
    revised = deepcopy(args)
    revised["groups"]["knowledge"][0]["content"] = {
        "definition": "只做桨板本体", "includes": ["本体"],
    }
    next_draft = ModelTurn(
        calls=(ToolCall(id="revised", name="category.create", arguments=revised),),
        ledger_call_id=uuid4(),
    )
    host.turns = iter([draft, next_draft])
    state = pure_graph.execute(kernel, scope, goal=f"{entry}\n{brief}", checkpointer=saver,
                               preload=("category_framing",))
    if entry == "创建品类并调研竞品":
        assert "先问首发地区" in str(host.captured_model_messages[0])
    if asked:
        pending = state["__interrupt__"][0].value["questions"]
        assert not host.prepared and len(pending) == 1 and pending[0]["allow_free_text"]
        assert "桨板本体和附件" in pending[0]["question"]
        state = pure_graph.execute(kernel, scope, answer={"category_scope": "只做桨板本体"},
                                   checkpointer=saver)
        assert "只做桨板本体" in str(host.captured_model_messages[-1])
        executed = [c for m in state["messages"] for c in m.get("tool_calls", [])]
        assert [c["arguments"] for c in executed] == [revised]
    assert len(host.prepared) == 1 and not host.writes
    assert state["__interrupt__"][0].value["type"] == "category_adoption"


def proof(scope, host, index=0):
    candidate = host.candidates[index]
    return VerifiedResolution("category_adoption", str(uuid4()), {
        "candidate_event_id": candidate["event_id"],
        "candidate_digest": candidate["payload"]["candidate_digest"],
        "run_id": str(scope.run_id), "receipt_id": str(uuid4()), "category_id": str(uuid4()),
        "cancel_epoch": scope.cancel_epoch,
    })


def test_candidate_waits_without_another_model_and_resume_does_not_reprepare():
    scope, host, kernel, saver = fixture()
    paused = start(scope, kernel, saver)
    assert paused["__interrupt__"][0].value == {
        "type": "category_adoption", "event_id": host.candidates[0]["event_id"],
        "run_id": str(scope.run_id), "candidate_digest": "1".zfill(64),
    }
    assert len(host.prefixes) == len(host.prepared) == host.contexts == 1
    answer = proof(scope, host)
    result = pure_graph.execute(kernel, scope, answer=answer, checkpointer=saver)
    assert result["output"]["status"] == "completed"
    assert result["consumed_input_refs"] == [answer.input_ref]
    assert result["pending_resolutions"] == []
    assert len(host.prepared) == host.contexts == 1 and len(host.prefixes) == 2
    again = pure_graph.execute(kernel, scope, answer=answer, checkpointer=saver)
    assert again == result and len(host.prefixes) == 2


def test_reload_same_wait_does_not_rerun_tools_or_model():
    scope, host, kernel, saver = fixture()
    original = start(scope, kernel, saver)
    again = pure_graph.execute(kernel, scope, goal="cannot replace goal", checkpointer=saver)
    assert again["__interrupt__"] == original["__interrupt__"]
    assert again["goal"] == "Synthetic category"
    assert len(host.prepared) == len(host.prefixes) == host.contexts == 1


def test_input_without_checkpoint_cannot_start_a_fresh_goal():
    scope, host, kernel, saver = fixture()
    with pytest.raises(DomainError):
        pure_graph.execute(kernel, scope, answer=proof(scope, host), checkpointer=saver)
    assert not host.prepared and not host.prefixes


def test_cancelled_run_does_not_resume_adoption():
    scope, host, kernel, saver = fixture()
    start(scope, kernel, saver)
    host.cancelled = True
    with pytest.raises(DomainError):
        pure_graph.execute(kernel, scope, answer=proof(scope, host), checkpointer=saver)
    assert len(host.prefixes) == 1


@pytest.mark.parametrize("field", ["event_id", "prepared_by_run_id", "candidate_digest"])
def test_invalid_candidate_wait_reference_fails_closed(field):
    scope, host, kernel, saver = fixture()
    if field == "event_id":
        host.candidates[0][field] = "invalid"
    else:
        host.candidates[0]["payload"][field] = "invalid"
    with pytest.raises(DomainError):
        start(scope, kernel, saver)
    assert len(host.prefixes) == len(host.prepared) == 1

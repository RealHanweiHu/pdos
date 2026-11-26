"""End-to-end integration tests for P0 (P202 + P203 + P204) without DB or provider."""

import json
from dataclasses import asdict
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import default_registry
from pdos_next.agent.kernel.bindings import ReadSource, SkillBinding, execution_key
from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.agent.kernel.disclosure import (
    CHAIN_KEY,
    binding_operations,
    disclosure,
    record_disclosure,
    recorded_order,
)
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.prompts import TEXT_FIRST_REPLY_VERSION, PromptCatalog
from pdos_next.agent.kernel.tool_failures import annotate
from pdos_next.agent.kernel.types import ModelTurn, RunScope, ToolCall
from pdos_next.agent.session.models import AgentRun, AgentToolCall
from pdos_next.agent.session.read_execution import verify_read_source
from pdos_next.core.service import digest
from pdos_next.errors import DomainError
from pdos_next.providers.agent_wire import native_channels
from tests.agent.kernel import pure_graph
from tests.agent.kernel.test_graph import Host


def _project_scope():
    return RunScope(*(uuid4() for _ in range(7)), project_id=uuid4())


def test_p0_kernel_appends_tools_in_prefix_order_across_skill_and_group_loads():
    registry = default_registry()
    prompt = PromptCatalog().version(TEXT_FIRST_REPLY_VERSION)
    turns = [
        ModelTurn(calls=(ToolCall(
            id="c1", name="skill.load", arguments={"name": "build_execution"},
        ),)),
        ModelTurn(calls=(ToolCall(
            id="c2", name="skill.load", arguments={"name": "build_execution/execution"},
        ),)),
        ModelTurn(text="已按需加载制造执行技能与执行工具组。"),
    ]
    host = Host(turns)
    kernel = AgentKernel(host, registry, prompt=prompt)
    scope = _project_scope()
    result = pure_graph.execute(kernel, scope, goal="登记这轮试模的实际配置")
    assert result["output"]["status"] == "completed"
    assert result["output"]["summary"] == "已按需加载制造执行技能与执行工具组。"

    turn_orders = [[tool["name"] for tool in tools] for _, tools in host.prefixes]
    assert len(turn_orders) == 3
    # Turn 1: zero skill -> no calc.* and no build writes.
    assert "calc.cost_subtotal" not in turn_orders[0]
    assert "build.create" not in turn_orders[0]
    # Turn 2: after loading build_execution -> exact prefix preserved, new tools appended at tail.
    assert turn_orders[1][: len(turn_orders[0])] == turn_orders[0]
    assert "calc.cost_subtotal" in turn_orders[1]
    assert "build.create" in turn_orders[1]
    assert "build.start" not in turn_orders[1]
    # Turn 3: after loading build_execution/execution -> exact prefix preserved again.
    assert turn_orders[2][: len(turn_orders[1])] == turn_orders[1]
    assert "build.start" in turn_orders[2]

    # Verify recorded_order reconstructs EVERY earlier turn's exact digest cleanly.
    versions = {"tool_definitions": {}}
    digests = []
    for order, (_, tools) in zip(turn_orders, host.prefixes, strict=True):
        d = digest(tools)
        digests.append(d)
        versions = {
            **versions,
            CHAIN_KEY: record_disclosure(versions, "main", order, d, preserve_order=True),
            "tool_definitions": {"main": d},
        }
    latest_order = recorded_order(versions, "main")
    assert list(latest_order) == turn_orders[2]
    # Turn 1 (no skills) reconstructed from latest_order matches Turn 1 digest.
    rebuilt_t1 = disclosure(registry, "main", (), scope, previous_order=latest_order)
    assert digest(rebuilt_t1) == digests[0]
    # Turn 2 (build_execution base) reconstructed from latest_order matches Turn 2 digest.
    skill = kernel.catalog.configuration("build_execution")
    b_t2 = SkillBinding(
        key=skill.key, version=skill.version, digest=skill.digest, load_event_id=uuid4(),
    )
    rebuilt_t2 = disclosure(
        registry, "main", binding_operations(kernel.catalog, [b_t2]), scope,
        previous_order=latest_order,
    )
    assert digest(rebuilt_t2) == digests[1]


def test_p0_text_first_reply_accepts_plain_text_after_business_tool_and_keeps_read_failure_guard():
    registry = default_registry()
    prompt = PromptCatalog().version(TEXT_FIRST_REPLY_VERSION)
    schema = AgentKernel(None, registry, prompt=prompt).output_schema("main")
    assert schema["title"] == "PaiTextFirstReplyChannels"
    assert native_channels(schema)

    # 1) Plain natural language answer after a successful business read tool.
    host_ok = Host([
        ModelTurn(calls=(ToolCall(id="r1", name="category.read", arguments={}),)),
        ModelTurn(text="当前品类范围已核对完成，边界包含车载充气泵。"),
    ])
    kernel_ok = AgentKernel(host_ok, registry, prompt=prompt)
    ok_result = pure_graph.execute(kernel_ok, _project_scope(), goal="查一下当前品类范围")
    assert ok_result["output"]["status"] == "completed"
    assert ok_result["output"]["summary"] == "当前品类范围已核对完成，边界包含车载充气泵。"
    # No forced pdos_agent_output nag message injected under text_first_reply.
    assert not any(
        "调用 pdos_agent_output 交付" in message.get("content", "")
        for message in host_ok.captured_model_messages[-1]
    )

    # 2) Failed read tool still downgrades plain-text answer to partial via attach_read_failures.
    class FailingHost(Host):
        def read(self, bound, spec, arguments, intent_key, *, source=None):
            raise DomainError("SOURCE_UNAVAILABLE", "资料暂不可用。")

    host_fail = FailingHost([
        ModelTurn(calls=(ToolCall(id="r1", name="category.read", arguments={}),)),
        ModelTurn(text="已尝试查询但当前品类资料暂时读取失败。"),
    ])
    kernel_fail = AgentKernel(host_fail, registry, prompt=prompt)
    fail_result = pure_graph.execute(kernel_fail, _project_scope(), goal="查一下当前品类范围")
    assert fail_result["output"]["status"] == "partial"
    assert fail_result["output"]["summary"] == "已尝试查询但当前品类资料暂时读取失败。"


def test_p0_skill_required_error_recovery_hint_and_verify_read_source_for_calc():
    annotated = annotate(
        {"error": DomainError(
            "FORBIDDEN_SCOPE", "此工具需要已加载并已启用的技能包。",
            detail={"reason_key": "skill_required"},
        ).payload()},
        "calc.cost_subtotal",
        [],
    )
    assert annotated["error"]["next_step"]["action"] == "fix_arguments"
    assert "skill.load" in annotated["error"]["next_step"]["hint"]

    # verify_read_source allows calc.cost_subtotal when owning skill is loaded with append-only
    # order, and refuses when no owning skill is in model.loaded_skills.
    registry = default_registry()
    catalog = SkillCatalog()
    skill = catalog.configuration("option_comparison")
    scope = _project_scope()
    spec = registry.get("calc.cost_subtotal")

    base_order = [t["name"] for t in disclosure(registry, "main", (), scope)]
    binding = SkillBinding(
        key=skill.key, version=skill.version, digest=skill.digest, load_event_id=uuid4(),
    )
    appended = disclosure(
        registry, "main", binding_operations(catalog, [binding]), scope, previous_order=base_order,
    )
    appended_names = [t["name"] for t in appended]
    assert appended_names[: len(base_order)] == base_order
    assert "calc.cost_subtotal" in appended_names[len(base_order) :]

    appended_digest = digest(appended)
    base_digest = digest(disclosure(registry, "main", (), scope))
    versions = {
        "model_version": "synthetic-model-v1",
        "model_route_digest": "a" * 64,
        "tool_definitions": {"main": appended_digest},
        "prompt_prefixes": {"main": "c" * 64},
        CHAIN_KEY: {
            "main": {"names": appended_names, "chain": [base_digest, appended_digest]},
        },
    }
    values = asdict(scope)
    values["id"] = values.pop("run_id")
    values = {k: v for k, v in values.items() if k in AgentRun.__table__.columns}
    values["data_categories"] = list(values["data_categories"])
    values["customer_identities"] = list(values["customer_identities"])
    run = AgentRun(**values, state="running", reverted_at=None, versions=versions)
    args = {"lines": []}
    model_call = AgentToolCall(
        id=uuid4(), tenant_id=run.tenant_id, run_id=run.id, tool="model", state="completed",
        error_code=None, receipt_id=None, call_key="model:req", input_digest="d" * 64,
        execution_binding={
            "kind": "model", "model_version": "synthetic-model-v1",
            "model_route_digest": "a" * 64, "tool_definitions_digest": appended_digest,
            "prompt_digest": "c" * 64, "isolation": "main", "cancel_epoch": 0,
            "loaded_skills": [binding.model_dump(mode="json")],
        },
        result={"calls": [{"id": "c1", "name": "calc.cost_subtotal", "arguments": args}]},
    )

    class _Session:
        def __init__(self, *rows):
            self._rows = {(type(r), r.id): r for r in rows}

        def get(self, model, ident):
            return self._rows.get((model, ident))

    source = ReadSource(model_call_id=model_call.id, response_index=0)
    intent = execution_key(run.id, model_call.id, 0)
    route = NS(version="synthetic-model-v1", digest="a" * 64)
    verified = verify_read_source(
        _Session(run, model_call), scope, run, spec, args, source, registry, route,
        catalog=catalog, intent_key=intent,
    )
    assert verified.tool_definitions_digest == appended_digest

    # Without loaded skill, calc.cost_subtotal is rejected.
    model_no_skill = AgentToolCall(
        id=uuid4(), tenant_id=run.tenant_id, run_id=run.id, tool="model", state="completed",
        error_code=None, receipt_id=None, call_key="model:req2", input_digest="e" * 64,
        execution_binding={
            "kind": "model", "model_version": "synthetic-model-v1",
            "model_route_digest": "a" * 64,
            "tool_definitions_digest": versions[CHAIN_KEY]["main"]["chain"][0],
            "prompt_digest": "c" * 64, "isolation": "main", "cancel_epoch": 0,
            "loaded_skills": [],
        },
        result={"calls": [{"id": "c2", "name": "calc.cost_subtotal", "arguments": args}]},
    )
    with pytest.raises(DomainError):
        verify_read_source(
            _Session(run, model_no_skill), scope, run, spec, args,
            ReadSource(model_call_id=model_no_skill.id, response_index=0),
            registry, route, catalog=catalog,
            intent_key=execution_key(run.id, model_no_skill.id, 0),
        )


def test_p0_combined_fixed_prefix_reduction_summary():
    registry = default_registry()
    prompts = PromptCatalog()
    old_prompt = prompts.version("1.5.1-grounded-reply-draft")
    new_prompt = prompts.version(TEXT_FIRST_REPLY_VERSION)
    old_sys, _ = old_prompt.compose(SkillCatalog(prompt_version=old_prompt.version).index)
    new_sys, _ = new_prompt.compose(SkillCatalog(prompt_version=new_prompt.version).index)
    scope = _project_scope()
    tools = disclosure(registry, "main", (), scope)
    old_total = estimate_tokens(old_sys) + estimate_tokens(json.dumps(tools, ensure_ascii=False))
    new_total = estimate_tokens(new_sys) + estimate_tokens(json.dumps(tools, ensure_ascii=False))
    # Prompt alone drops by >2,000 tokens on top of P0-1's 4,611 tool token savings.
    assert new_total < old_total - 2_000
    assert estimate_tokens(new_prompt.content) < 1_700

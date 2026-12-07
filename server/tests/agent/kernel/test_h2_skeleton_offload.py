"""D786① (P219): Default skeleton offload + result.read handle, fail-closed, and cache metrics."""

from dataclasses import replace
from uuid import uuid4

from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.agent.session.context_observability import provider_cache_summary
from pdos_next.agent.subtasks.result_continuation import (
    ResultReadInput,
    can_offload_skeleton,
    serialized,
)
from tests.agent.kernel.test_bound_read_host import make_host, read
from tests.agent.kernel.test_result_continuation import host


def test_oversized_ordinary_read_offloads_to_compact_skeleton_with_result_read_handle():
    f = host()
    f.host.adapters = replace(f.host.adapters, skeleton_offload=True)
    f.result = {
        "items": [
            {
                "id": f"item-{i}",
                "title": f"型号条目 {i}",
                "status": "active",
                "body": "长内容" * 300,
            }
            for i in range(25)
        ],
        "has_more": True,
        "next_cursor": "cur-25",
    }
    full = read(f)
    view = f.host.tool_message(f.scope, f.spec, full)

    assert view["offloaded"] is True
    assert view["format"] == "structured_skeleton"
    assert view["truncated"] is True
    assert view["total_items"] == 25
    assert view["read_more"] == {
        "tool": "result.read",
        "arguments": {"handle": view["result_handle"], "page": 1},
    }
    assert view["skeleton"]["collection_field"] == "items"
    assert len(view["skeleton"]["sample_refs"]) <= 5
    assert estimate_tokens(serialized(view)) <= 450

    # Full payload remains intact in ledger and recoverable via result.read(handle, page=1)
    page1 = f.host.continue_result(
        f.scope, ResultReadInput(handle=view["result_handle"], page=1)
    )
    assert page1["page"] == 1 and page1["format"] == "json_fragment"


def test_evidence_and_receipt_payloads_fail_closed_never_offload_to_skeleton():
    f = make_host()
    f.host.adapters = replace(f.host.adapters, skeleton_offload=True)
    f.result = {
        "rows": [{"citation_id": str(uuid4()), "quote": "受保护原文" * 3000}],
    }
    full = read(f)
    assert can_offload_skeleton(f.spec.name, f.result) is False
    view = f.host.tool_message(f.scope, f.spec, full)
    assert view["format"] == "json_fragment"
    assert "offloaded" not in view

    # Tool-prefix fence also fails closed even for plain payloads.
    assert can_offload_skeleton("assistant.search", {"items": [{"id": "1"}]}) is False
    assert can_offload_skeleton("evidence.search", {"items": [{"id": "1"}]}) is False
    assert can_offload_skeleton("research.read", {"items": [{"id": "1"}]}) is False


def test_isolated_subtask_reads_never_offload_to_skeleton():
    from pdos_next.agent.domain_bindings.tools import default_registry
    from pdos_next.agent.kernel.registry import ToolRegistry
    from pdos_next.core.service import digest

    f = host()
    f.spec = replace(f.spec, isolations=frozenset({"main", "extract"}))
    reg = ToolRegistry([f.spec, default_registry().get("result.read")])
    f.host.adapters = replace(f.host.adapters, tool_registry=reg, skeleton_offload=True)
    f.scope = replace(f.scope, isolation="extract")
    binding = {
        **f.model.execution_binding,
        "isolation": "extract",
        "tool_definitions_digest": digest(reg.definitions("extract")),
    }
    f.model.execution_binding = binding
    f.run.versions["tool_definitions"]["extract"] = binding["tool_definitions_digest"]
    f.run.versions["prompt_prefixes"]["extract"] = binding["prompt_digest"]
    full = read(f)
    view = f.host.tool_message(f.scope, f.spec, full)
    assert view["format"] == "json_fragment"
    assert "offloaded" not in view


def test_provider_cache_summary_aggregates_per_provider_without_fabricating_unreported():
    summary = provider_cache_summary([
        {
            "provider": "anthropic",
            "usage": {
                "input_tokens": 10000,
                "cache_read_tokens": 7500,
                "cache_creation_tokens": 500,
            },
        },
        {
            "provider": "anthropic",
            "usage": {"input_tokens": 10000, "cache_read_tokens": 8500, "cache_creation_tokens": 0},
        },
        {
            "provider": "minimax",
            "usage": {"input_tokens": 8000, "cache_read_tokens": 0, "cache_creation_tokens": 0},
        },
    ])
    assert summary["anthropic"]["calls"] == 2
    assert summary["anthropic"]["cache_hit_ratio"] == 0.8
    assert summary["anthropic"]["reporting"] == "positive_usage_reported"
    assert summary["minimax"]["calls"] == 1
    assert summary["minimax"]["cache_hit_ratio"] is None
    assert summary["minimax"]["reporting"] == "zero_or_unreported"


def _sized(f, ratio):
    """An items payload whose estimate is about ``ratio`` times the spec's budget."""
    target = int(f.spec.max_result_tokens * ratio)
    items, i = [], 0
    while estimate_tokens(serialized({"items": items, "has_more": False})) < target:
        items.append({"id": f"item-{i}", "title": f"条目 {i}", "status": "active",
                      "body": "合成内容" * 20})
        i += 1
    return {"items": items, "has_more": False}


def test_read_slightly_over_budget_returns_whole_in_main_conversation():
    """D831: a skeleton for a result just over budget cost two result.read pages, each a
    model round and a full re-read; a whole result within 25% is cheaper on every count."""
    f = host()
    f.host.adapters = replace(f.host.adapters, skeleton_offload=True)
    f.result = _sized(f, 1.1)
    full = read(f)
    assert f.host.tool_message(f.scope, f.spec, full) == full

    f = host()
    f.host.adapters = replace(f.host.adapters, skeleton_offload=True)
    f.result = _sized(f, 1.4)
    view = f.host.tool_message(f.scope, f.spec, read(f))
    assert view["offloaded"] is True and view["format"] == "structured_skeleton"

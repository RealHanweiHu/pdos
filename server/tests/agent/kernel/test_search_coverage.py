from types import SimpleNamespace

from pdos_next.agent.enterprise_search.assistant_answer import (
    apply_search_coverage,
    search_coverage,
)


def read(key, count=None, *, partial=False):
    return SimpleNamespace(tool="assistant.search", input_digest=key,
                           state="failed" if count is None else "completed",
                           error_code="SOURCE_UNAVAILABLE" if count is None else None,
                           result={"returned": count,
                                   "coverage": {"status": "partial" if partial else "current"}})


def test_mixed_queries_and_retries_keep_distinct_outcomes():
    rows = [read("first", 0), read("second")]
    coverage = search_coverage(rows)
    assert coverage["attempts"] == [{"state": "read", "returned": 0}, {"state": "incomplete"}]
    assert search_coverage(rows + [read("third", 0)])["incomplete_queries"] == 1
    assert search_coverage(rows + [read("second", 0)]) is None
    assert search_coverage([read("a", 0, partial=True)])["empty_queries"] == 0

    out = {"status": "partial", "summary": "两次查询都没有结果",
           "result": {"assistant": {"lookup": "no_match", "unknowns": [], "coverage": {}}}}
    apply_search_coverage(out, coverage, "当前范围", keep_answer=False)
    assert "两次" not in out["summary"] and "未能完成" in out["summary"]
    assert out["result"]["assistant"]["lookup"] == "incomplete"


def test_no_successful_query_and_a_separately_grounded_answer():
    failed = search_coverage([read("one")])
    out = {"status": "completed", "summary": "已核对的历史事实",
           "result": {"assistant": {"lookup": "cited", "coverage": {}}}}
    apply_search_coverage(out, failed, "当前范围", keep_answer=True)
    assert out["status"] == "partial" and out["summary"] == "已核对的历史事实"
    assert "没有找到" not in out["result"]["assistant"]["notice"]


# D733, P181: an answer built on what memory gave this Run survives one failed query.

from contextlib import contextmanager  # noqa: E402
from uuid import uuid4  # noqa: E402

import pytest  # noqa: E402

from pdos_next.agent.enterprise_search import assistant_answer  # noqa: E402

ANSWER = "按团队备忘，车规项目没选恒通，因为它没有 IATF 16949 证书；这条未形成正式决定。"


def attach_with(monkeypatch, usage=None, tool_results=()):
    from pdos_next.agent.enterprise_search import assistant_ledger, assistant_sources, navigation
    from pdos_next.agent.kernel.prompts import GROUNDED_REPLY_VERSION

    empty = SimpleNamespace(tool="assistant.search", input_digest="first", state="completed",
                            error_code=None, result={"returned": 0, "items": [],
                                                     "as_of": "2026-11-23T00:00:00+00:00",
                                                     "coverage": {"status": "current"}})
    failed = read("second")
    session = SimpleNamespace(scalars=lambda _query: SimpleNamespace(all=lambda: [empty, failed]),
                              scalar=lambda _query: uuid4())
    run = SimpleNamespace(id=uuid4(), versions={
        "prompt_identities": {"main": {"version": GROUNDED_REPLY_VERSION}},
        **({"memory_usage": usage} if usage is not None else {})})

    @contextmanager
    def transaction(_scope):
        yield session, run

    @contextmanager
    def snapshot(*_args):
        yield None

    monkeypatch.setattr(assistant_ledger, "completed", lambda *_a, **_k: [(empty, {})])
    monkeypatch.setattr(assistant_ledger, "issued", lambda *_a, **_k: {})
    monkeypatch.setattr(assistant_answer, "extraction_rows", lambda *_a: [])
    monkeypatch.setattr(assistant_sources, "human_snapshot", snapshot)
    monkeypatch.setattr(navigation, "links", lambda *_a: {})
    adapter = SimpleNamespace(store=SimpleNamespace(transaction=transaction, engine=None),
                              _current=lambda *_a, **_k: ({}, {}))
    scope = SimpleNamespace(tenant_id=uuid4(), run_id=uuid4(), category_id=uuid4(),
                            project_id=None, proposal_id=None, product_id=None)
    output = {"status": "completed", "summary": ANSWER, "result": {"assistant": {}}}
    return assistant_answer.attach(adapter, scope, output, list(tool_results))


@pytest.mark.parametrize("usage, tool_results", [
    ({"scope_notes": [{"note_id": "s1", "revision": 1, "zone": "background"}]}, ()),
    ({"notes": [{"note_id": "n1", "revision": 2, "zone": "constraint"}]}, ()),
    ({}, [{"tool": "memory.search", "value": {"items": [{"run_id": "r1"}]}}]),
])
def test_an_answer_from_recalled_memory_is_kept_when_one_query_fails(monkeypatch, usage,
                                                                     tool_results):
    out = attach_with(monkeypatch, usage, tool_results)
    assistant = out["result"]["assistant"]
    assert out["summary"] == ANSWER and out["status"] == "partial"
    assert "未能完成" in assistant["notice"] and assistant["lookup"] == "incomplete"


@pytest.mark.parametrize("usage, tool_results", [
    (None, ()),
    ({"episodes": ["r1"], "catalog": ["r1"]}, ()),
    ({}, [{"tool": "memory.search", "value": {"items": [], "notes": []}}]),
])
def test_without_recalled_memory_the_notice_still_replaces_the_answer(monkeypatch, usage,
                                                                      tool_results):
    out = attach_with(monkeypatch, usage, tool_results)
    assert ANSWER not in out["summary"] and "未能完成" in out["summary"]
    assert out["result"]["assistant"]["lookup"] == "incomplete"

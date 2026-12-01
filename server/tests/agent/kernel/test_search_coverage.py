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


# P238: a query that did not complete and material that was not all searchable are
# told apart; the second no longer marks an answer with found records as partial.

from pdos_next.agent.enterprise_search.assistant_answer import search_query  # noqa: E402
from pdos_next.core.service import digest  # noqa: E402


def test_failed_and_limited_queries_are_counted_apart_and_failures_are_named():
    limited, failed = read("a", 2, partial=True), read("b")
    failed.error_code = "RATE_LIMITED"
    coverage = search_coverage([limited, failed, read("c", 0)],
                               lambda row: "供应商 交期" if row is failed else None)
    assert (coverage["incomplete_queries"], coverage["limited_queries"]) == (1, 1)
    assert coverage["empty_queries"] == 1 and coverage["matched_queries"] == 1
    assert coverage["failed"] == [{"reason": "请求过于频繁", "query": "供应商 交期"}]
    assert search_coverage([read("a", 2, partial=True)])["failed"] == []

    out = {"status": "completed", "summary": "原回答",
           "result": {"assistant": {"lookup": "cited", "notice": None, "coverage": {}}}}
    apply_search_coverage(out, coverage, "当前范围", keep_answer=True)
    notice = out["result"]["assistant"]["notice"]
    assert out["status"] == "partial" and out["summary"] == "原回答"
    assert "「供应商 交期」请求过于频繁" in notice and "可以让我重查" in notice
    assert "结果可能不全" in notice


def test_search_depth_budget_exhaustion_is_not_mislabeled_as_rate_limit():
    budget_hit = read("depth-limit")
    budget_hit.error_code = "RATE_LIMITED"
    budget_hit.result = {"reason": "MODEL_BUDGET_EXCEEDED"}
    direct_budget = read("depth-limit-2")
    direct_budget.error_code = "MODEL_BUDGET_EXCEEDED"
    coverage = search_coverage([budget_hit, direct_budget])
    assert coverage["failed"] == [
        {"reason": "本轮查找次数已达上限"},
        {"reason": "本轮查找次数已达上限"},
    ]


def test_a_failure_whose_words_cannot_be_recovered_still_says_why():
    out = {"status": "completed", "summary": "原回答",
           "result": {"assistant": {"lookup": "cited", "coverage": {}}}}
    apply_search_coverage(out, search_coverage([read("one")]), "当前范围", keep_answer=True)
    assert "未能完成（资料或检索服务暂时不可用）" in out["result"]["assistant"]["notice"]


def test_limited_material_with_records_found_leaves_the_answer_complete():
    coverage = search_coverage([read("a", 3, partial=True)])
    out = {"status": "completed", "summary": "原回答",
           "result": {"assistant": {"lookup": "uncited", "notice": "找到 3 条相关记录",
                                    "unknowns": ["待确认"], "coverage": {}}}}
    apply_search_coverage(out, coverage, "当前范围", keep_answer=True, matched=True)
    assistant = out["result"]["assistant"]
    assert out["status"] == "completed" and out["summary"] == "原回答"
    assert assistant["lookup"] == "uncited" and assistant["unknowns"] == ["待确认"]
    assert assistant["notice"].startswith("找到 3 条相关记录")
    assert "结果可能不全" in assistant["notice"]
    assert assistant["coverage"]["search"]["limited_queries"] == 1


@pytest.mark.parametrize("keep", [False, True])
def test_limited_material_with_nothing_found_cannot_say_there_is_none(keep):
    coverage = search_coverage([read("a", 0, partial=True)])
    out = {"status": "completed", "summary": "没有相关记录。",
           "result": {"assistant": {"lookup": "no_match", "unknowns": [],
                                    "notice": "在当前范围中没有找到相关记录", "coverage": {}}}}
    apply_search_coverage(out, coverage, "当前范围", keep_answer=keep, matched=False)
    assistant = out["result"]["assistant"]
    assert out["status"] == "partial" and assistant["lookup"] == "incomplete"
    assert "不能确认没有" in assistant["notice"] and "未能完成" not in assistant["notice"]
    assert (out["summary"] == "没有相关记录。") is keep


def test_search_query_comes_only_from_the_bound_request_that_digests_to_the_call():
    model_id = uuid4()
    arguments = {"kind": "enterprise", "limit": 10, "query": "  立项   提案 " + "阶段" * 30}
    from pdos_next.agent.kernel.bindings import execution_key

    run = SimpleNamespace(id=uuid4(), tenant_id=uuid4())
    scope = SimpleNamespace(cancel_epoch=0)
    facts = dict(model_version="v1", model_route_digest="1" * 64,
                 tool_definitions_digest="2" * 64, prompt_digest="3" * 64,
                 isolation="main", cancel_epoch=0)
    model = SimpleNamespace(id=model_id, tool="model", state="completed", error_code=None,
                            tenant_id=run.tenant_id, run_id=run.id, execution_binding=facts,
                            result={"calls": [{"name": "workspace.search",
                                               "arguments": arguments}]})
    session = SimpleNamespace(get=lambda _model, identity: model if identity == model_id else None)
    key = execution_key(run.id, model_id, 0)
    binding = dict(**facts, model_call_id=model_id, response_index=0, call_key=key,
                   read_kind="ordinary/v1", tool="workspace.search", run_id=run.id,
                   tenant_id=run.tenant_id, session_id=uuid4(), requester_id=uuid4(),
                   writer_id=uuid4(), category_id=None, product_id=None, proposal_id=None,
                   private_context=False, data_categories=[], customer_identities=[])
    call = SimpleNamespace(tool="workspace.search", receipt_id=None, call_key=key,
                           run_id=run.id, tenant_id=run.tenant_id, execution_binding=binding,
                           input_digest=digest(["workspace.search", arguments]))
    words = search_query(session, scope, run, call)
    assert words.startswith("立项 提案 阶段") and words.endswith("…") and len(words) == 41
    model.run_id = uuid4()
    assert search_query(session, scope, run, call) is None
    model.run_id = run.id
    call.input_digest = digest(["workspace.search", {**arguments, "query": "别的"}])
    assert search_query(session, scope, run, call) is None


def test_failure_details_are_bounded_and_unrecognized_coverage_cannot_prove_a_match():
    failed = [read(str(i)) for i in range(6)]
    unknown = read("unverified", 4)
    unknown.result.pop("coverage")
    calls = []
    coverage = search_coverage([*failed, unknown], lambda row: calls.append(row) or "合成问题")
    assert coverage["incomplete_queries"] == 7 and coverage["matched_queries"] == 0
    assert len(coverage["failed"]) == len(calls) == 3


def test_a_grounded_answer_with_found_records_is_not_partial_for_limited_material(monkeypatch):
    from pdos_next.agent.enterprise_search import assistant_ledger, assistant_sources, navigation
    from pdos_next.agent.kernel.prompts import GROUNDED_REPLY_VERSION

    cid = str(uuid4())
    found = SimpleNamespace(tool="assistant.search", input_digest="first", state="completed",
                            error_code=None, result={
                                "returned": 1, "items": [{"citation_id": cid}],
                                "as_of": "2026-11-30T00:00:00+00:00",
                                "coverage": {"status": "partial"}})
    session = SimpleNamespace(scalars=lambda _query: SimpleNamespace(all=lambda: [found]),
                              scalar=lambda _query: uuid4())
    run = SimpleNamespace(id=uuid4(), versions={
        "prompt_identities": {"main": {"version": GROUNDED_REPLY_VERSION}}})

    @contextmanager
    def transaction(_scope):
        yield session, run

    @contextmanager
    def snapshot(*_args):
        yield None

    source = {"source_type": "change", "source_id": "s1", "is_current": True,
              "read_basis_status": "current", "updated": False}
    monkeypatch.setattr(assistant_ledger, "completed", lambda *_a, **_k: [(found, {})])
    monkeypatch.setattr(assistant_ledger, "issued", lambda *_a, **_k: {cid: {}})
    monkeypatch.setattr(assistant_answer, "extraction_rows", lambda *_a: [])
    monkeypatch.setattr(assistant_sources, "human_snapshot", snapshot)
    monkeypatch.setattr(navigation, "links", lambda *_a: {})
    adapter = SimpleNamespace(store=SimpleNamespace(transaction=transaction, engine=None),
                              _current=lambda *_a, **_k: ({cid: source}, {}))
    scope = SimpleNamespace(tenant_id=uuid4(), run_id=uuid4(), category_id=uuid4(),
                            project_id=None, proposal_id=None, product_id=None)
    output = {"status": "completed", "summary": ANSWER, "result": {"assistant": {}}}
    out = assistant_answer.attach(adapter, scope, output, [])
    assistant = out["result"]["assistant"]
    assert out["status"] == "completed" and out["summary"] == ANSWER
    assert "unfinished" not in out and assistant["lookup"] == "uncited"
    assert "找到 1 条相关记录" in assistant["notice"] and "结果可能不全" in assistant["notice"]

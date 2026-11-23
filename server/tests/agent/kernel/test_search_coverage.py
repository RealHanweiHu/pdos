from types import SimpleNamespace

from pdos_next.agent.enterprise_search.assistant_answer import (
    apply_search_coverage,
    search_coverage,
)


def read(key, count=None, *, partial=False):
    return SimpleNamespace(input_digest=key, state="failed" if count is None else "completed",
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

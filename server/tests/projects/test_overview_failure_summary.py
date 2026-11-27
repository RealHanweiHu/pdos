"""Unit regression for D43 live catch: structured planning failures in project overview."""

from pdos_next.domain.projects.cockpit.overview import _failure_summary


def test_failure_summary_handles_structured_dicts_and_strings():
    assert _failure_summary(None) == ""
    assert _failure_summary([]) == ""
    assert _failure_summary(["缺角色映射", "  "]) == "缺角色映射"
    assert (
        _failure_summary(
            [
                {"reason_key": "fixed_context_exceeds_window", "message": "上下文超出上限"},
                {"summary": "请缩小范围"},
                {"reason": "INTERNAL_ONLY_CODE"},
            ]
        )
        == "上下文超出上限；请缩小范围"
    )
    assert _failure_summary([{"code": "INTERNAL_ONLY"}]) == ""

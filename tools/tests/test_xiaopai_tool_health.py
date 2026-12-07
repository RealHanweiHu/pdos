"""Offline tests for tools/xiaopai_tool_health.py (D834, D836)."""

from collections import Counter

import xiaopai_tool_health as health


def event(run, kind, tool=None, call=None, **extra):
    row = {"target": None, "code": None, "reason_key": None, "origin": None,
           "next_step": None, "key": None, "fields": None, **extra}
    return (run, kind, tool, call, row["target"], row["code"], row["reason_key"],
            row["origin"], row["next_step"], row["key"], row["fields"])


RUNS = [("r1", "completed", None, False, "conversation"),
        ("r2", "partial", None, False, "conversation")]


def test_tool_success_counts_failures_and_unaccounted_calls_against_the_rate():
    events = [
        event("r1", "tool_started", "category.read", "a"),
        event("r1", "tool_finished", "category.read", "a"),
        event("r1", "tool_started", "category.read", "b"),
        event("r1", "tool_failed", "category.read", "b", code="VALIDATION_FAILED",
              origin="arguments", fields=["kind:literal_error"]),
        event("r2", "tool_started", "category.read", "c"),
        event("r2", "tool_failed", "nope.one", "d", code="FORBIDDEN_SCOPE"),
    ]
    report = health.summarize(events, RUNS)
    rows = {row["tool"]: row for row in report["tools"]}
    read = rows["category.read"]
    assert (read["attempts"], read["returned"], read["failed"], read["unaccounted"]) == (3, 1, 1, 1)
    assert read["success_rate"] == round(1 / 3, 3)
    assert read["top_reasons"] == [("VALIDATION_FAILED/arguments kind:literal_error", 1)]
    assert rows["nope.one"]["refused_before_start"] == 1
    assert report["telemetry_complete"] is True and report["candidates"] is None


def test_candidate_adoption_uses_page_states_and_category_adoption_events():
    events = [
        event("r1", "skill_loaded", key="work_management"),
        event("r1", "domain_candidate"),
        event("r1", "domain_candidate"),
        event("r2", "category_candidate"),
        event("r2", "category_adopted"),
    ]
    outcomes = {"r1": Counter(adopted=1, set_aside=1, unavailable=3)}
    report = health.summarize(events, RUNS, outcomes)
    review = report["candidates"]
    # The unavailable ones were never anyone's to decide; they stay out of the rate.
    assert review["adopted"] == 2 and review["set_aside"] == 1 and review["unavailable"] == 3
    assert review["adoption_rate"] == round(2 / 3, 3)
    assert report["skills"]["work_management"]["adopted"] == 1
    assert report["skills"]["work_management"]["reviewable"] == 2
    assert "采纳率 67%" in health.render(report, ("pdos_test", 5432), "2026-12-06")

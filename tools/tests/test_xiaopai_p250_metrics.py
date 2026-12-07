"""P250 weekly measures: which rows count as direct, card, undone and exception."""

import xiaopai_p250_metrics as metrics


def row(run, *, week="2026-W49", conversation=True, instructed=False, automatic=False,
        reverted=False, stepped_back=False, tool="work.task.accept"):
    return {"week": week, "run_id": run, "conversation": conversation, "reverted": reverted,
            "tool": tool, "instructed": instructed, "automatic": automatic,
            "stepped_back": stepped_back}


def test_card_share_counts_writing_conversation_turns_with_any_card():
    [week] = metrics.summarize([
        row("a", instructed=True),
        row("a", instructed=True, stepped_back=True),
        row("b", automatic=True),
        row("c"),  # a card in a conversation turn
        row("c", instructed=True),
        row("d", conversation=False),  # an automation's card: an exception, not a turn
    ])
    assert week["direct"] == 4 and week["instructed"] == 3 and week["automatic"] == 1
    assert week["writing_turns"] == 3 and week["card_turns"] == 1
    assert week["card_share"] == 0.333
    assert week["instructed_undone"] == 1 and week["undo_rate"] == 0.333
    assert week["exceptions"] == 2
    assert week["instructed_by_tool"] == {"work.task.accept": 3}


def test_a_reverted_run_undoes_its_instructed_and_automatic_writes():
    [week] = metrics.summarize([
        row("a", instructed=True, reverted=True),
        row("a", automatic=True, reverted=True),
    ])
    assert week["instructed_undone"] == 1 and week["automatic_undone"] == 1


def test_weeks_are_kept_apart_and_empty_rates_stay_unknown():
    weeks = metrics.summarize([row("a", week="2026-W48"), row("b", week="2026-W49")])
    assert [w["week"] for w in weeks] == ["2026-W48", "2026-W49"]
    assert all(w["undo_rate"] is None and w["card_share"] == 1.0 for w in weeks)
    text = metrics.render(weeks, ("pdos_test", 5432), "2026-12-01")
    assert "100.0% ⚠" in text and "| 2026-W49 |" in text


def mark(week="2026-W49", run="r1", verdict=None, skills=("work_management@2.0",),
         prompt="abc", as_drafted=0, rewritten=0):
    return {"week": week, "run_id": run, "verdict": verdict, "skills": list(skills),
            "prompt": prompt, "as_drafted": as_drafted, "rewritten": rewritten}


def test_d856_useful_and_rewrite_rates_by_week_skill_and_prompt():
    marks = metrics.summarize_marks([
        mark(run="r1", verdict="useful", as_drafted=2),
        mark(run="r2", verdict="not_useful", rewritten=1, skills=("proposal_drafting@1.4",)),
        mark(run="r3", verdict="useful", prompt="def", skills=()),
    ])
    week = marks["weeks"]["2026-W49"]
    assert (week["useful"], week["not_useful"], week["useful_rate"]) == (2, 1, 0.667)
    assert (week["as_drafted"], week["rewritten"], week["rewrite_rate"]) == (2, 1, 0.333)
    assert marks["skills"]["work_management@2.0"]["useful_rate"] == 1.0
    assert marks["skills"]["proposal_drafting@1.4"]["rewrite_rate"] == 1.0
    assert marks["skills"]["(未加载技能)"]["useful"] == 1
    assert marks["prompts"]["def"]["useful"] == 1
    assert "D856" in metrics.render_marks(marks)


def test_d856_without_marks_rates_stay_unknown():
    marks = metrics.summarize_marks([mark(as_drafted=0, rewritten=0)])
    week = marks["weeks"]["2026-W49"]
    assert week["useful_rate"] is None and week["rewrite_rate"] is None
    assert "没有评价" in metrics.render_marks(metrics.summarize_marks([]))

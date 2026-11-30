"""D806 B3 / P232: grouping rules and headline figures of the tooling progress view."""

from pdos_next.domain.projects import tooling_progress as progress


def _milestone(step, *, planned=None, task=None):
    return {"step": step, "planned_finish": planned, "task": task}


def _wait(**values):
    return {
        "state": "open", "initiated_at": None, "promised_at": None, "promise_due": False,
        **values,
    }


def _mold(*rounds):
    return {
        "rounds": [{"step": progress.round_step(label), "recorded_at": at} for label, at in rounds],
        "rework_count": max(0, len(rounds) - 1),
    }


def test_mold_text_names_tooling_work_but_not_part_numbers():
    assert progress.mold_text("向模具厂确认 DFM")
    assert progress.mold_text(None, "T1 样品到样")
    assert progress.mold_text("t0 首样")
    assert not progress.mold_text("电芯厂审核", "ST12 支架", "T100 测试", None)


def test_round_and_task_steps():
    assert progress.round_step("T0") == "t0" and progress.round_step("第二次 T1") == "t1"
    assert progress.round_step("T2") is None and progress.round_step("") is None
    assert progress.task_step(["mold_supplier_award"], "模具厂报价对比与定点") == "award"
    assert progress.task_step(["tooling_release"], "开模 3D 与图纸放行") == "award"
    assert progress.task_step(["mold_t1_samples"], "模具 T1 样品") == "t1"
    # A hand-made task has no outcome key; its title can still name the round.
    assert progress.task_step([], "跟模具厂要 T0 样") == "t0"
    assert progress.task_step(["reliability_report"], "可靠性报告") is None


def test_summary_prefers_recorded_facts_over_plan_dates():
    milestones = [
        _milestone("award", planned="2027-01-05T09:00:00Z"),
        _milestone("t0", planned="2027-02-10T09:00:00Z", task={
            "state": "accepted", "promised_at": "2027-02-08T09:00:00+00:00", "accepted_at": None,
        }),
        _milestone("t1", planned="2027-02-24T09:00:00Z", task={
            "state": "completed", "promised_at": None,
            "accepted_at": "2027-02-20T08:00:00+00:00",
        }),
    ]
    waits = [
        _wait(initiated_at="2027-01-06T02:00:00+00:00", promised_at="2027-02-09T00:00:00+00:00"),
        _wait(promised_at="2027-02-03T00:00:00+00:00", promise_due=True),
        _wait(state="closed", promised_at="2027-01-20T00:00:00+00:00"),
    ]
    molds = [_mold(("T0", "2027-02-11T03:00:00+00:00"), ("T2", "2027-03-01T03:00:00+00:00"))]
    summary = progress.summarize(milestones, molds, waits)
    # 发包: the wait's actual initiation, with the plan date kept beside it.
    assert summary["award"] == {
        "at": "2027-01-06T02:00:00+00:00", "basis": "wait",
        "planned": "2027-01-05T09:00:00Z", "state": None,
    }
    # T0: a recorded trial round wins; the assignee's own promise is the plan date shown.
    assert summary["t0"]["at"] == "2027-02-11T03:00:00+00:00"
    assert summary["t0"]["basis"] == "trial"
    assert summary["t0"]["planned"] == "2027-02-08T09:00:00+00:00"
    # T1: no round named T1, so the accepted task is the fact.
    assert summary["t1"]["at"] == "2027-02-20T08:00:00+00:00" and summary["t1"]["basis"] == "task"
    assert summary["rework_count"] == 1 and summary["trial_rounds"] == 2
    # The earliest promise among open waits; a closed wait no longer counts.
    assert summary["expected_arrival"] == "2027-02-03T00:00:00+00:00"
    assert summary["arrival_overdue"] is True


def test_summary_estimates_nothing_without_facts():
    summary = progress.summarize([], [], [])
    assert summary["award"] == {"at": None, "basis": None, "planned": None, "state": None}
    assert summary["t0"]["at"] is None and summary["t1"]["planned"] is None
    # No tooling record is "not recorded", not "zero reworks".
    assert summary["rework_count"] is None and summary["trial_rounds"] is None
    assert summary["expected_arrival"] is None and summary["arrival_overdue"] is False

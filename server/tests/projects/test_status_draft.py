"""D812 / P239: a status update drafted by rules from recorded facts, never by a model."""

from zoneinfo import ZoneInfo

from pdos_next.domain.projects.work import status_draft as draft

ZONE = ZoneInfo("Asia/Shanghai")


def _task(n, title, **extra):
    return {"id": f"00000000-0000-4000-8000-{n:012d}", "revision": n, "title": title, **extra}


def _facts(**tasks):
    groups = {key: [] for key in draft.GROUPS}
    return {
        "since": "2026-11-23T02:00:00+00:00",
        "as_of": "2026-11-30T02:00:00+00:00",
        "tasks": {**groups, **tasks},
    }


def test_every_sentence_states_a_recorded_fact_and_mentioned_tasks_are_referenced():
    engineer, manager = {"id": "e", "name": "走查-工程师"}, {"id": "m", "name": "走查-项目经理"}
    facts = _facts(
        accepted=[_task(1, "结构 3D 设计")],
        submitted=[_task(2, "滤网仓密封结构确认", recipient=manager)],
        started=[_task(3, "模具 T1 样品", promised_at="2026-12-03T09:00:00+00:00", due_soon=True)],
        ongoing=[_task(4, "EVT 样机")],
        assigned=[_task(5, "可靠性测试报告", assignee=engineer)],
        returned=[_task(6, "进风格栅脱模角复核")],
        unassigned=[_task(8, "跟模具厂确认 T0 首样")],
    )
    facts |= {
        "stage": {"name": "设计", "reason": None},
        "health": {"label": "有风险", "reason": "1 项承诺已逾期且未确认履行"},
        "node": {"name": "设计出口", "baseline": "2026-12-17T09:00:00+00:00",
                 "forecast": "2026-12-20T09:00:00+00:00", "delay_days": 3},
        "cost": {"target": "39.50", "estimate": "42.20", "delta": "2.70", "currency": "CNY"},
        "issues": {"total": 3, "high": 1},
        "overdue": [_task(7, "竞品实测对比", promised_at="2026-11-29T02:00:00+00:00",
                          promisor={"id": "r", "name": "评审人"})],
    }
    result = draft.compose(facts, ZONE)
    assert result["fact_summary"].split("\n") == [
        "本期（11月23日 至 11月30日）",
        "已完成并验收 1 项：结构 3D 设计。",
        "已提交、等验收 1 项：滤网仓密封结构确认（等 走查-项目经理 验收）。",
        "本期开工 1 项：模具 T1 样品（承诺 12月3日）。",
        "进行中 1 项：EVT 样机。",
        "已分派、待接受 1 项：可靠性测试报告（分派给 走查-工程师）。",
        "退回修改 1 项：进风格栅脱模角复核。",
        "尚未分派 1 项：跟模具厂确认 T0 首样。",
        "阶段：设计；健康度：有风险（1 项承诺已逾期且未确认履行）。",
        "下一节点：设计出口，预测 12月20日，比基线晚 3 天。",
        "成本：单件目标 39.50 CNY，当前估算 42.20 CNY，高出目标 2.70。",
        "问题：未关 3 项（其中高风险 1 项）。",
        "逾期承诺 1 项：竞品实测对比（承诺 11月29日，承诺人 评审人）。",
    ]
    assert result["next_steps"].split("\n") == [
        "待验收：滤网仓密封结构确认（等 走查-项目经理 验收）。",
        "待接受：可靠性测试报告（分派给 走查-工程师）。",
        "待重新提交：进风格栅脱模角复核。",
        "待分派：跟模具厂确认 T0 首样。",
        "7 天内到期：模具 T1 样品（承诺 12月3日）。",
        "逾期承诺：竞品实测对比，请承诺人更新日期或由接收人核对履行。",
        "下一节点：设计出口（预测 12月20日）。",
    ]
    # Only the tasks the two texts name are referenced, each at the revision that was read.
    assert result["task_refs"] == [
        {"id": f"00000000-0000-4000-8000-{n:012d}", "revision": n} for n in (1, 2, 3, 4, 5, 6, 8)
    ]


def test_a_quiet_period_says_so_and_estimates_nothing():
    result = draft.compose(_facts(), ZONE)
    assert result["fact_summary"] == "本期（11月23日 至 11月30日）\n本期没有任务状态变化。"
    assert result["next_steps"] == draft.NO_STEPS and result["task_refs"] == []
    # No framework yet: the reason is stated; cost and issues with no record are left out.
    partial = _facts() | {
        "stage": {"name": None, "reason": "尚未采用阶段模板"},
        "node": {"name": None},
        "cost": {"target": "39.50", "estimate": None, "delta": None, "currency": "CNY"},
        "issues": {"total": 0, "high": 0},
    }
    text = draft.compose(partial, ZONE)["fact_summary"]
    assert "阶段：尚未采用阶段模板。" in text and "成本：单件目标 39.50 CNY，尚未估算。" in text
    assert "问题" not in text and "下一节点" not in text


def test_long_lists_name_the_first_few_and_count_the_rest_and_cost_reads_both_ways():
    many = [_task(n, f"任务 {n}") for n in range(1, 12)]
    result = draft.compose(_facts(ongoing=many), ZONE)
    named = "、".join(f"任务 {n}" for n in range(1, 9))
    assert f"进行中 11 项：{named} 等 11 项。" in result["fact_summary"]
    assert len(result["task_refs"]) == 11
    under = _facts() | {"cost": {"target": "40", "estimate": "38.5", "delta": "-1.5",
                                 "currency": "CNY"}}
    assert "低于目标 1.5。" in draft.compose(under, ZONE)["fact_summary"]
    level = _facts() | {"cost": {"target": "40", "estimate": "40", "delta": "0", "currency": "CNY"}}
    assert "与目标持平。" in draft.compose(level, ZONE)["fact_summary"]
    on_time = _facts() | {"node": {"name": "设计出口", "baseline": "2026-12-17T09:00:00+00:00",
                                   "forecast": "2026-12-16T09:00:00+00:00", "delay_days": 0}}
    assert "下一节点：设计出口，预测 12月16日，未晚于基线。" in (
        draft.compose(on_time, ZONE)["fact_summary"]
    )


def test_dates_follow_the_reader_s_zone_and_an_unknown_zone_falls_back():
    facts = _facts()
    assert draft.compose(facts, draft._zone("America/Los_Angeles"))["fact_summary"].startswith(
        "本期（11月22日 至 11月29日）"
    )
    assert draft.compose(facts, draft._zone("Not/AZone"))["fact_summary"].startswith(
        "本期（11月23日 至 11月30日）"
    )
    assert draft._zone(None).key == "Asia/Shanghai"


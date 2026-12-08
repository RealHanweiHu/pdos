"""D812 / P240: the week on one page is the cockpit's own rows, laid out by rules."""

# ruff: noqa: E501 -- the expected page is written out line by line

from zoneinfo import ZoneInfo

from pdos_next.domain.projects.cockpit import weekly

ZONE = ZoneInfo("Asia/Shanghai")
SINCE, AS_OF = "2026-11-23T02:00:00+00:00", "2026-11-30T02:00:00+00:00"


def _row(key, name, *, state="ok", label="正常", reason=None, stage="设计", delay=None,
         forecast=None, delta=None, open_issues=0, update=None, missing=False, created=None,
         owner="张三", slip=None):
    return {
        "project": {"id": key, "name": name, "created_at": created or "2026-10-01T00:00:00+00:00",
                    "owner": {"id": "o", "name": owner}, "category": {"id": "c", "name": "充气泵"}},
        "stage": {"adopted": stage is not None, "current": stage},
        "health": {"state": state, "label": label, "reason": reason},
        "next_node": {"name": f"{stage}出口" if stage else None, "delay_days": delay,
                      "slip": {"state": slip or ("late" if delay else "on_track")},
                      "times": {"baseline": "2026-12-17T09:00:00+00:00" if forecast else None,
                                "forecast": forecast}},
        "metrics": {"open_issues": open_issues, "cost_delta": delta, "currency": "CNY"},
        "latest_update": update,
        "status_update_missing": missing,
    }


def _board(*rows, unavailable=0):
    states = (("blocked", "有阻塞"), ("unknown", "待核对"), ("risk", "有风险"), ("ok", "正常"))
    return {
        "as_of": AS_OF,
        "items": list(rows),
        "unavailable_count": unavailable,
        "summary": {"health": [
            {"state": state, "label": label,
             "count": sum(1 for row in rows if row["health"]["state"] == state)}
            for state, label in states
        ]},
    }


def test_the_page_answers_who_is_late_who_is_over_cost_and_how_many_issues_opened():
    board = _board(
        _row("a2", "净化器 A2", state="risk", label="有风险", reason="1 项承诺已逾期且未确认履行",
             stage="概念", delay=3, forecast="2026-12-20T09:00:00+00:00", delta="2.70",
             open_issues=3, missing=True),
        _row("a3", "净化器 A3", stage=None, state="unknown", label="待核对", delta="-1.5",
             update={"first_sentence": "结构 3D 已验收", "created_at": "2026-11-28T03:00:00+00:00",
                     "actor": None}),
        _row("w1", "充气泵 W1", delay=0, forecast="2026-12-10T09:00:00+00:00", delta="0",
             created="2026-11-29T01:00:00+00:00", owner="李四",
             update={"first_sentence": "上周的进展", "created_at": "2026-11-20T03:00:00+00:00",
                     "actor": None}),
        unavailable=1,
    )
    page = weekly.compose(
        board, since=SINCE, opened={"a2": 2, "a3": 1}, closed={"a2": 1},
        gates={"w1": [{"stage": "立项规划", "at": "2026-11-29T05:00:00+00:00"}]}, zone=ZONE,
    )
    assert page["headline"] == {
        "projects": 3,
        "health": [{"state": "blocked", "label": "有阻塞", "count": 0},
                   {"state": "unknown", "label": "待核对", "count": 1},
                   {"state": "risk", "label": "有风险", "count": 1},
                   {"state": "ok", "label": "正常", "count": 1}],
        "delayed": 1, "over_cost": 1, "issues_opened": 3, "issues_closed": 1, "issues_open": 3,
        "gates_passed": 1, "new_projects": 1, "updates_published": 1, "updates_missing": 1,
        "unavailable": 1,
    }
    assert [line["id"] for line in page["delayed"]] == ["a2"]
    assert [line["id"] for line in page["over_cost"]] == ["a2"]
    assert [line["id"] for line in page["at_risk"]] == ["a2"]
    assert page["text"].split("\n") == [
        "项目周报 · 11月23日 至 11月30日",
        "在办 3 个项目：待核对 1、有风险 1、正常 1。",
        "延期 1 个：净化器 A2 比基线晚 3 天（下一节点 概念出口，预测 12月20日，负责人 张三）。",
        "成本超目标 1 个：净化器 A2 单件成本高出 2.70 CNY。",
        "问题：本周新开 3 项、关闭 1 项，未关共 3 项（净化器 A2 新开 2、关闭 1、净化器 A3 新开 1）。",
        "需要关注：净化器 A2 有风险（1 项承诺已逾期且未确认履行）。",
        "本周通过节点：充气泵 W1 立项规划。",
        "本周新立项：充气泵 W1。",
        "周报：本周已发 1 个，逾期未发 1 个（净化器 A2）。",
        "另有 1 个项目当前读不到，未计入。",
        "",
        "各项目",
        "· 净化器 A2｜概念阶段｜有风险｜下一节点 概念出口 12月20日，晚 3 天｜单件成本高出 2.70 CNY｜未关问题 3"
        "｜周报逾期未发",
        "· 净化器 A3｜未采用阶段框架｜待核对｜单件成本低于目标 1.5 CNY｜进展（11月28日）：结构 3D 已验收",
        "· 充气泵 W1｜设计阶段｜正常｜下一节点 设计出口 12月10日｜单件成本与目标持平"
        "｜进展（11月20日）：上周的进展",
    ]
    # An update from before the week is shown with its date but not counted as this week's.
    assert page["projects"][2]["update"]["this_week"] is False


def test_a_node_finished_late_is_not_a_delayed_project():
    """D880: the cockpit counts a late next node; one already finished late reads "done"."""
    board = _board(
        _row("d1", "充气泵 D1", delay=4, forecast="2026-12-21T09:00:00+00:00", slip="done"),
        _row("d2", "充气泵 D2", delay=2, forecast="2026-12-19T09:00:00+00:00"),
    )
    page = weekly.compose(board, since=SINCE, opened={}, closed={}, gates={}, zone=ZONE)
    assert [line["id"] for line in page["delayed"]] == ["d2"]
    assert page["headline"]["delayed"] == 1


def test_a_quiet_week_says_so_plainly_and_nothing_is_estimated():
    page = weekly.compose(_board(_row("p", "净化器 A2")), since=SINCE, opened={}, closed={},
                          gates={}, zone=ZONE)
    assert page["text"].split("\n")[:6] == [
        "项目周报 · 11月23日 至 11月30日",
        "在办 1 个项目：正常 1。",
        "延期：没有项目的下一节点晚于基线。",
        "成本：没有项目的估算高于目标。",
        "问题：本周新开 0 项、关闭 0 项，未关共 0 项。",
        "周报：本周已发 0 个。",
    ]
    assert page["delayed"] == page["over_cost"] == page["at_risk"] == []
    empty = weekly.compose(_board(), since=SINCE, opened={}, closed={}, gates={}, zone=ZONE)
    assert empty["headline"]["projects"] == 0 and "各项目" not in empty["text"]


def test_long_lists_are_counted_and_dates_follow_the_reader_s_zone():
    rows = [_row(f"p{n}", f"项目 {n}", delay=n, forecast="2026-12-20T09:00:00+00:00")
            for n in range(1, 9)]
    page = weekly.compose(_board(*rows), since=SINCE, opened={}, closed={}, gates={},
                          zone=weekly._zone("America/Los_Angeles"))
    # The most delayed come first; beyond six the rest are counted.
    assert [line["id"] for line in page["delayed"]][:2] == ["p8", "p7"]
    late = page["text"].split("\n")[2]
    assert late.startswith("延期 8 个：项目 8 比基线晚 8 天") and late.endswith(" 等 8 个。")
    assert page["text"].startswith("项目周报 · 11月22日 至 11月29日")
    assert weekly._zone("Not/AZone").key == "Asia/Shanghai"

"""业务数字登记表：页面与小Pai 必须报出同一个数的业务数字。

Every business figure a person reads on a page and can also ask 小Pai about is registered once
here: what it means, which domain rule computes it, and where it sits in each surface that
reports it. A parity test per scene builds real data once, reads every surface of the scene and
checks every registered figure of that scene with `agree`; a figure that two surfaces report
differently fails there. Adding a figure to a page or a tool without registering it is what let
the six 12-07 divergences through (D876–D881); registering it makes the next one fail a test.

A reading's path is dotted keys into the surface's JSON; a leading ``#`` means "the length of",
and ``#items[field]`` counts the items whose ``field`` is set (truthy). A leading ``?`` marks a
section a surface may leave out when it has nothing to say (no stage nodes yet, a section that
cannot be read): absent there reads as `ABSENT`, so absent on one surface and present on
another still differs.
"""

from dataclasses import dataclass

SURFACES = {
    # Pages (the JSON the browser renders).
    "page.project_overview": "项目概览 GET /v1/categories/{c}/products/{p}/projects/{id}/overview",
    "page.project_cockpit": "经理驾驶舱 GET /v1/personal/project-cockpit（该项目一行）",
    "page.my_work": "我的工作 GET /v1/personal/boards",
    "page.project_work": "项目任务页 GET /v1/categories/{c}/products/{p}/project-work",
    "page.cockpit_board": "经理驾驶舱整页 GET /v1/personal/project-cockpit",
    "page.weekly": "项目周报 GET /v1/personal/project-cockpit/weekly",
    "page.tooling": "开模进度 GET /v1/categories/{c}/products/{p}/projects/{id}/tooling-progress",
    "page.proposal": "立项书 GET /v1/categories/{c}/proposals/{id}（立项摘要）",
    "page.tracking": "问题页 GET /v1/categories/{c}/products/{p}/projects/{id}/tracking",
    "page.governance": "治理页 GET /v1/categories/{c}/products/{p}/projects/{id}/governance",
    "page.build_tests": "Build 测试记录 GET /v1/categories/{c}/products/{p}/verification-results"
    "?build_id=",
    "page.build_execution": "Build 产出与样件 GET /v1/categories/{c}/products/{p}/build-execution"
    "（该 Build 一项：build_counts[build_id]）",
    "page.pilots": "试产 GET /v1/categories/{c}/products/{p}/pilots?project_id="
    "（该 Build 的试产：figures 里 build_id 相同的行）",
    # 小Pai tools (the JSON the model reads).
    "xiaopai.project_status": "project.status.read",
    "xiaopai.personal_work": "personal.work.read（不带参数的总览）",
    "xiaopai.work_tasks": "work.task.read（不带筛选，一页读全）",
    "xiaopai.personal_projects": "personal.work.read（queue=projects）",
    "xiaopai.weekly": "my_work.read（queue=weekly）",
    "xiaopai.tooling": "project.tooling_progress.read",
    "xiaopai.proposal": "proposal.read",
    "xiaopai.build": "build.read（带 build_id，结果的 figures）",
}

SCENES = {
    "project": (
        "page.project_overview", "page.project_cockpit", "xiaopai.project_status",
    ),
    "my_work": ("page.my_work", "xiaopai.personal_work"),
    "tasks": ("page.project_overview", "page.project_work", "xiaopai.work_tasks"),
    "portfolio": (
        "page.cockpit_board", "page.weekly", "xiaopai.personal_projects", "xiaopai.weekly",
    ),
    "tooling": ("page.tooling", "xiaopai.tooling"),
    "proposal": ("page.proposal", "xiaopai.proposal"),
    "issues_gate": ("page.tracking", "page.governance", "xiaopai.project_status"),
    "build": ("page.build_tests", "page.build_execution", "page.pilots", "xiaopai.build"),
}


@dataclass(frozen=True)
class Figure:
    key: str
    name: str
    meaning: str
    rule: str
    readings: tuple[tuple[str, str], ...]


FIGURES = (
    Figure(
        "project.stage", "项目阶段",
        "项目当前所处的已采纳阶段。",
        "domain/projects/cockpit/status._stage（概览同源）",
        (("page.project_overview", "stage"), ("xiaopai.project_status", "stage")),
    ),
    Figure(
        "project.health", "健康度",
        "按健康规则判出的状态与文字。",
        "domain/projects/cockpit/rules.HEALTH_RULES",
        (
            ("page.project_overview", "health.state"),
            ("page.project_cockpit", "health.state"),
            ("xiaopai.project_status", "health.state"),
        ),
    ),
    Figure(
        "project.overdue_tasks", "逾期任务数",
        "已派、已承接或进行中，且本身截止时刻已过的任务（P253、D878）。",
        "domain/projects/governance/service.overdue_tasks + work/effective_due.OVERDUE_STATES",
        (
            ("page.project_overview", "#health.basis.overdue_tasks"),
            ("xiaopai.project_status", "#overdue_tasks.items"),
        ),
    ),
    Figure(
        "project.next_node_delay_days", "下一节点延期天数",
        "下一个未完成节点的预测晚于基线的日历天数。",
        "domain/projects/cockpit/rules.delay_days",
        (
            ("page.project_cockpit", "next_node.delay_days"),
            ("xiaopai.project_status", "next_node.delay_days"),
        ),
    ),
    Figure(
        "project.open_issues", "未关问题数",
        "未关闭的问题与质量问题，不含风险（D876、P258）。",
        "domain/projects/tracking.open_issue_summaries(types=('issue',)) + 未关质量问题",
        (
            ("page.project_overview", "#risks.issues"),
            ("page.project_cockpit", "metrics.open_issues"),
            ("xiaopai.project_status", "open_issues.total"),
        ),
    ),
    Figure(
        "project.open_risks", "未关风险数",
        "同一问题列表里未关闭的风险（D876、P258）。",
        "domain/projects/tracking.open_issue_summaries(types=('risk',))",
        (
            ("page.project_overview", "#risks.risks"),
            ("xiaopai.project_status", "open_risks.total"),
        ),
    ),
    Figure(
        "project.progress.total", "进度范围内任务数",
        "当前阶段的任务（阶段里没有任务时为全部任务），不含已取消（D911）。",
        "domain/projects/cockpit/progress.progress",
        (
            ("page.project_overview", "progress.total"),
            ("xiaopai.project_status", "progress.total"),
        ),
    ),
    Figure(
        "project.progress.done", "已完成任务数",
        "进度范围内已完成的任务（D911）。",
        "domain/projects/cockpit/progress.progress",
        (
            ("page.project_overview", "progress.done"),
            ("xiaopai.project_status", "progress.done"),
        ),
    ),
    Figure(
        "project.progress.behind", "落后计划任务数",
        "按计划此刻应完成的任务数减已完成数，不小于 0（D911）。",
        "domain/projects/cockpit/progress.progress",
        (
            ("page.project_overview", "progress.behind"),
            ("xiaopai.project_status", "progress.behind"),
        ),
    ),
    Figure(
        "project.concept_cost_delta", "概念成本差额",
        "当前成本估算减立项目标成本。",
        "domain/projects/tracking.project_cost",
        (
            ("page.project_overview", "concept_cost.delta"),
            ("xiaopai.project_status", "concept_cost.delta"),
        ),
    ),
    Figure(
        "project.due_soon", "七天内到期数",
        "已派、已承接或进行中且本身截止日期在今起七天内的任务，加上期限在七天内的未关立项待办（D981）。",
        "domain/projects/cockpit/deadlines.due_soon + rules.due_soon",
        (
            ("page.project_overview", "#risks.due_soon"),
            ("xiaopai.project_status", "due_soon.total"),
        ),
    ),
    Figure(
        "project.overdue_waits", "外部等待超期数",
        "未关闭、且对方声明的承诺时间已过或已到内部下次检查点的外部等待；不是违约判定（D981）。",
        "domain/projects/cockpit/deadlines.overdue_waits + external_wait/rules.OVERDUE_ESCALATIONS",
        (
            ("page.project_overview", "#risks.overdue_waits"),
            ("xiaopai.project_status", "overdue_waits.total"),
        ),
    ),
    Figure(
        "project.review_metrics", "阶段评审指标",
        "当前阶段按固定测试或试产结果算出的评审指标：EVT 主要功能通过率、PVT 整机直通率等，"
        "含通过/不通过/无法判定数、总数、百分比与是否达标（D981）。",
        "domain/projects/governance/metrics.evaluate（EVT）、governance/pilot_metrics.calculate（PVT）",
        (
            ("page.project_overview", "?next_node.exit_outcomes.review_metrics"),
            ("page.project_cockpit", "?exit_outcomes.review_metrics"),
            ("xiaopai.project_status", "?next_node.exit_outcomes.review_metrics"),
        ),
    ),
    Figure(
        "project.next_build", "下一轮试制",
        "尚未开工的试制轮次里计划开工最早的一个：名称、类型、计划数量与单位、计划起止（D981）。",
        "domain/projects/cockpit/overview._next_build",
        (
            ("page.project_overview", "?next_build.build"),
            ("xiaopai.project_status", "?next_build.build"),
        ),
    ),
    Figure(
        "project.builds_unavailable", "暂时读不到的试制轮次数",
        "本项目里来源暂不可读、没有列出的试制轮次（D981）。",
        "domain/builds/service.list_builds（unavailable_count）",
        (
            ("page.project_overview", "?next_build.unavailable_count"),
            ("xiaopai.project_status", "?next_build.unavailable_count"),
        ),
    ),
    *(
        Figure(
            f"my_work.{board}", name, meaning, "domain/my_work/boards.read",
            (
                ("page.my_work", f"counts.{board}"),
                ("xiaopai.personal_work", f"overview.counts.{board}"),
            ),
        )
        for board, name, meaning in (
            ("decide", "待我决定", "等本人决定的事项数（决定看板）。"),
            ("do", "待我办理", "本人要办的事项数（办理看板）。"),
            ("wait", "等别人", "本人在等别人的事项数（等待看板）。"),
            ("late", "已逾期", "三块看板里已逾期的事项数（服务器判定，D879）。"),
        )
    ),
    *(
        Figure(
            f"my_work.queue.{queue}", f"{name}队列总数", meaning,
            "domain/my_work/project_work.read / attention.read（total_records）",
            (("page.my_work", f"{source}.{queue}.total_records"),
             ("xiaopai.personal_work", f"summary.{queue}")),
        )
        for queue, source, name, meaning in (
            ("tasks", "project_work", "我的任务", "本人名下进行中的任务，整队列计数（D877）。"),
            ("decide", "attention", "待决定", "等本人决定的事项，整队列计数。"),
            ("receive", "attention", "待接收", "等本人接收的事项，整队列计数。"),
            ("verify", "attention", "待验收", "等本人验收的事项，整队列计数。"),
            ("external", "attention", "外部等待", "本人登记的外部等待，整队列计数。"),
        )
    ),
    Figure(
        "work.tasks", "任务数",
        "项目当前任务的条数（任务页列表与小Pai 不带筛选的总数，D878）。",
        "domain/projects/work/views.workspace",
        (("page.project_work", "#tasks"), ("xiaopai.work_tasks", "total_records")),
    ),
    Figure(
        "work.blocked", "受阻任务数",
        "被未关闭的阻塞型外部等待卡住的任务（D878）。",
        "domain/projects/work/views._blocked",
        (("page.project_work", "#tasks[blocked]"), ("xiaopai.work_tasks", "#items[blocked]")),
    ),
    Figure(
        "work.overdue", "逾期任务数",
        "已派、已承接或进行中且本身截止时刻已过的任务；任务页按同一规则标“已逾期”（D878、D879）。",
        "work/effective_due.OVERDUE_STATES + due_at",
        (
            ("page.project_overview", "#health.basis.overdue_tasks"),
            ("xiaopai.work_tasks", "#items[overdue]"),
        ),
    ),
    Figure(
        "portfolio.delayed", "延期项目数",
        "下一节点预测晚于基线（`rules.slip` 为 late）的项目；节点已完成的不算（D880）。",
        "domain/projects/cockpit/rules.slip",
        (
            ("page.cockpit_board", "summary.slipped_nodes"),
            ("page.weekly", "headline.delayed"),
            ("xiaopai.personal_projects", "projects.summary.delayed"),
            ("xiaopai.weekly", "weekly.headline.delayed"),
        ),
    ),
    Figure(
        "my_work.kinds", "各类事项数",
        "按类型（任务、验收、风险、外部等待……）分的件数。",
        "domain/my_work/boards.read",
        (("page.my_work", "kinds"), ("xiaopai.personal_work", "overview.kinds")),
    ),
    *(
        Figure(
            f"cockpit.{key}", name, meaning, "domain/projects/cockpit/portfolio.cockpit",
            (
                ("page.cockpit_board", f"summary.{path}"),
                ("xiaopai.weekly", f"weekly.cockpit.{path}"),
            ),
        )
        for key, path, name, meaning in (
            ("active", "active", "在办项目数", "本人可读、状态为进行中的项目（D981）。"),
            ("health", "health", "各健康度项目数", "按健康规则分档的项目数（D981）。"),
            ("stage_decisions", "my_stage_decisions", "待我决定的阶段评审数",
             "评审待决且本人是负责人的项目数（D981）。"),
            ("resource_conflicts", "resource_conflicts.count", "资源冲突数",
             "未来四周内超载或多项目冲突的岗位周次（D981）。"),
            ("agent_exceptions", "agent_exceptions.count", "自动化例外数",
             "可读项目里未处理的自动化例外（D401、D981）。"),
        )
    ),
    Figure(
        "portfolio.updates_missing", "逾期未发周报的项目数",
        "已过发布宽限期仍未发布项目周报的项目（D981）。",
        "domain/projects/work/status_cadence.batch_cadence_states",
        (
            ("page.cockpit_board", "summary.status_updates_missing.count"),
            ("page.weekly", "headline.updates_missing"),
            ("xiaopai.weekly", "weekly.headline.updates_missing"),
        ),
    ),
    *(
        Figure(
            f"weekly.{key}", name, meaning, "domain/projects/cockpit/weekly.compose",
            (("page.weekly", f"headline.{key}"), ("xiaopai.weekly", f"weekly.headline.{key}")),
        )
        for key, name, meaning in (
            ("over_cost", "成本超目标项目数", "概念成本估算高于目标成本的项目（D981）。"),
            ("issues_opened", "本周新开问题数", "最近七天新登记的问题与质量问题（D981）。"),
            ("issues_closed", "本周关闭问题数", "最近七天关闭的问题与质量问题（D981）。"),
            ("issues_open", "未关问题总数", "可读项目当前未关问题合计（D981）。"),
            ("gates_passed", "本周通过节点数", "最近七天具名通过的阶段评审（D981）。"),
            ("new_projects", "本周新立项数", "最近七天新建的项目（D981）。"),
            ("updates_published", "本周已发周报数", "最近七天发布过项目周报的项目（D981）。"),
        )
    ),
    *(
        Figure(
            f"tooling.{key}", name, meaning, "domain/projects/tooling_progress.summarize",
            (("page.tooling", f"summary.{path}"), ("xiaopai.tooling", f"summary.{path}")),
        )
        for key, path, name, meaning in (
            ("award", "award.at", "开模定点时间", "已记录的开模发起时间（D981）。"),
            ("t0", "t0.at", "T0 时间", "已记录的首次试模时间（D981）。"),
            ("t1", "t1.at", "T1 时间", "已记录的 T1 试模时间（D981）。"),
            ("rework", "rework_count", "修模次数", "各套模具修模次数合计（D981）。"),
            ("rounds", "trial_rounds", "试模轮次", "各套模具已登记的试模轮次合计（D981）。"),
            ("arrival", "expected_arrival", "预计到货", "未关等待里最早的供方承诺时间（D981）。"),
            ("arrival_overdue", "arrival_overdue", "到货已逾期", "上述承诺时间已过（D981）。"),
        )
    ),
    *(
        Figure(
            f"issues.{kind}", f"{name}未关闭与已关闭数",
            f"问题页按类型筛选后的“未关闭 N · 已关闭 M”：{meaning}"
            "不是“未关闭”的都算已关闭（D981）。",
            "domain/projects/tracking.issue_counts",
            (
                ("page.tracking", f"counts.{kind}"),
                ("xiaopai.project_status", f"issue_counts.{kind}"),
            ),
        )
        for kind, name, meaning in (
            ("all", "全部", "问题、风险与质量问题合计。"),
            ("issue", "问题", "已经发生的问题（含立项定下的）。"),
            ("risk", "风险", "可能发生的风险（含立项定下的）。"),
            ("quality", "质量问题", "受控流程里的质量问题，已合并的不列。"),
        )
    ),
    *(
        Figure(
            f"gate.{key}", name, meaning, "domain/projects/governance/service.gate_counts",
            (
                ("page.governance", f"gate.counts.{key}"),
                ("xiaopai.project_status", f"gate_counts.{key}"),
            ),
        )
        for key, name, meaning in (
            ("checks_ready", "就绪出口项数", "当前阶段出口项里满足或有条件满足的（D981）。"),
            ("checks_total", "出口项总数", "当前阶段的全部出口项（D981）。"),
            ("metrics_met", "达标评审指标数", "当前阶段评审指标里已达标的（D981）。"),
            ("metrics_total", "评审指标总数", "当前阶段的全部评审指标（D981）。"),
        )
    ),
    *(
        Figure(
            f"build.{key}", name, meaning, rule,
            ((page, page_path), ("xiaopai.build", f"figures.{path}")),
        )
        for key, name, meaning, rule, page, page_path, path in (
            ("lots", "批次数", "该 Build 已登记的产出批次（D981）。",
             "domain/builds/execution/figures.build_execution_figures",
             "page.build_execution", "lots", "execution.lots"),
            ("samples", "样件数", "该 Build 已建立身份的样件（D981）。",
             "domain/builds/execution/figures.build_execution_figures",
             "page.build_execution", "samples", "execution.samples"),
            ("test_runs", "测试运行数", "该 Build 的测试运行，每个运行按当前版本计一次（D981）。",
             "domain/verification/results/figures.build_test_figures",
             "page.build_tests", "figures.runs", "tests.runs"),
            ("test_coverage", "各测试运行覆盖",
             "每个运行的样件数、测试项数、配对数、已测与未测配对数（D981）。",
             "domain/verification/results/figures.build_test_figures",
             "page.build_tests", "figures.by_run", "tests.by_run"),
            ("pilot_rates", "试产首遍良率与最终合格率",
             "该 Build 每次试产当前观察记下的首遍良率与最终合格率原值（分子、分母、值、状态），"
             "不重算（D981）。",
             "domain/manufacturing/trials/figures.pilot_figures",
             "page.pilots", "figures", "pilots"),
        )
    ),
    *(
        Figure(
            f"proposal.{field}", name, meaning,
            "domain/categories/preproject/economics.economics",
            (("page.proposal", f"economics.{field}"), ("xiaopai.proposal", f"economics.{field}")),
        )
        for field, name, meaning in (
            ("unit_margin", "单台毛利", "到手净价减单件目标成本；零售价不参与计算（P256、D980）。"),
            ("margin_percent", "毛利率", "单台毛利除以到手净价，百分数保留一位小数（D980）。"),
            ("payback_units", "模具回收台数", "模具投入除以单台毛利，不足一台进位（D980）。"),
            ("total_margin", "预计总毛利", "单台毛利乘预计销量（D980）。"),
            ("notes", "算不出的原因", "上面哪一项没算、为什么（D980）。"),
        )
    ),
)


ABSENT = "<absent>"


def value_at(payload, path):
    optional = path.startswith("?")
    count = path.lstrip("?").startswith("#")
    path_part, _, field = path.lstrip("?#").partition("[")
    value = payload
    for key in path_part.split("."):
        if not isinstance(value, dict) or key not in value:
            if optional:
                return ABSENT
            raise KeyError(f"{path}: no {key!r}")
        value = value[key]
    if field:
        return sum(1 for item in value if item.get(field.rstrip("]")))
    return len(value) if count else value


def scene_figures(scene):
    surfaces = set(SCENES[scene])
    return tuple(
        figure for figure in FIGURES
        if {surface for surface, _ in figure.readings} <= surfaces
    )


def agree(scene, payloads):
    """Check every figure of the scene on the surfaces' payloads; return what each read."""
    missing = set(SCENES[scene]) - set(payloads)
    if missing:
        raise AssertionError(f"scene {scene} lacks surfaces {sorted(missing)}")
    readings, differing = {}, {}
    for figure in scene_figures(scene):
        values = {surface: value_at(payloads[surface], path) for surface, path in figure.readings}
        readings[figure.key] = values
        if len({repr(value) for value in values.values()}) > 1:
            differing[f"{figure.key}（{figure.name}）"] = values
    if differing:
        raise AssertionError(f"page and 小Pai report different figures: {differing}")
    return readings

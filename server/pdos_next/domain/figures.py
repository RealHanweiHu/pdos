"""业务数字登记表：页面与小Pai 必须报出同一个数的业务数字。

Every business figure a person reads on a page and can also ask 小Pai about is registered once
here: what it means, which domain rule computes it, and where it sits in each surface that
reports it. A parity test per scene builds real data once, reads every surface of the scene and
checks every registered figure of that scene with `agree`; a figure that two surfaces report
differently fails there. Adding a figure to a page or a tool without registering it is what let
the six 12-07 divergences through (D876–D881); registering it makes the next one fail a test.

A reading's path is dotted keys into the surface's JSON; a leading ``#`` means "the length of",
and ``#items[field]`` counts the items whose ``field`` is set (truthy).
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
    # 小Pai tools (the JSON the model reads).
    "xiaopai.project_status": "project.status.read",
    "xiaopai.personal_work": "personal.work.read（不带参数的总览）",
    "xiaopai.work_tasks": "work.task.read（不带筛选，一页读全）",
    "xiaopai.personal_projects": "personal.work.read（queue=projects）",
}

SCENES = {
    "project": (
        "page.project_overview", "page.project_cockpit", "xiaopai.project_status",
    ),
    "my_work": ("page.my_work", "xiaopai.personal_work"),
    "tasks": ("page.project_overview", "page.project_work", "xiaopai.work_tasks"),
    "portfolio": ("page.cockpit_board", "page.weekly", "xiaopai.personal_projects"),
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
        ),
    ),
    Figure(
        "my_work.kinds", "各类事项数",
        "按类型（任务、验收、风险、外部等待……）分的件数。",
        "domain/my_work/boards.read",
        (("page.my_work", "kinds"), ("xiaopai.personal_work", "overview.kinds")),
    ),
)


def value_at(payload, path):
    count = path.startswith("#")
    path_part, _, field = path.lstrip("#").partition("[")
    value = payload
    for key in path_part.split("."):
        if not isinstance(value, dict) or key not in value:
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

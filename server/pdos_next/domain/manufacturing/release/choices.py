"""What a release package can cite: the project's current test runs, issues and changes (D850 M-4).

Read-only. Each choice is the current version of a record the reader may see, with the same
exact `{id, revision}` the package payload carries; the release owner still checks every
cited record again when the package is assembled, so this list decides nothing.
"""

from uuid import UUID

from sqlalchemy import and_, or_, select

from pdos_next.core.request_proof import snapshot_get
from pdos_next.core.service import require_access
from pdos_next.domain.builds.models import Build
from pdos_next.domain.change.execution.models import ChangeCurrent, ChangeRequestVersion
from pdos_next.domain.manufacturing.release.material_owner import _accessible
from pdos_next.domain.projects.models import Project
from pdos_next.domain.quality.execution.models import QualityIssueCurrent, QualityIssueVersion
from pdos_next.domain.verification.launch.models import (
    VerificationRunCurrent,
    VerificationRunVersion,
)
from pdos_next.errors import DomainError

RUN_STATES = {
    "planned": "计划中",
    "running": "进行中",
    "results_pending": "待出结果",
    "reviewed": "已评审",
    "disposed": "已处置",
}
RUN_RESULTS = {"pass": "通过", "fail": "不通过", "indeterminate": "无法判定", "invalid": "无效"}
ISSUE_STATES = {
    "open": "待处理",
    "triaged": "已分诊",
    "actioning": "处理中",
    "awaiting_verification": "待验证",
    "closed": "已关闭",
}
CHANGE_STATES = {
    "draft": "草稿",
    "analysis": "分析中",
    "review": "待批准",
    "approved": "已批准",
    "implementing": "实施中",
    "verifying": "验证中",
    "closed": "已关闭",
}


def _visible(row, ctx, pid):
    return _accessible(row, ctx, pid)


def _current(s, ctx, pid, pointer, key, revision, version, project_id):
    """Current versions of one record kind in this project that the reader may see."""
    pointers = list(
        s.scalars(
            select(pointer).where(pointer.tenant_id == ctx.tenant_id, pointer.product_id == pid)
        )
    )
    if not pointers:
        return []
    clauses = [
        and_(getattr(version, key) == getattr(row, key), version.revision == getattr(row, revision))
        for row in pointers
    ]
    rows = s.scalars(
        select(version).where(
            version.tenant_id == ctx.tenant_id, version.product_id == pid, or_(*clauses)
        )
    )
    return [row for row in rows if row.project_id == project_id and _visible(row, ctx, pid)]


def _title(snapshot, fallback):
    value = snapshot.get("title") if isinstance(snapshot, dict) else None
    if not isinstance(value, str) and isinstance(snapshot, dict):
        request = snapshot.get("request")
        value = request.get("title") if isinstance(request, dict) else None
    return " ".join(value.split())[:80] if isinstance(value, str) and value.strip() else fallback


def release_choices(s, ctx, pid, *, project_id: UUID):
    require_access(s, ctx, pid)
    # The same access rule the release owner applies when the package is assembled.
    if not _accessible(snapshot_get(s, Project, project_id, scope_id=pid), ctx, pid):
        raise DomainError("FORBIDDEN_SCOPE", "所选项目不可读取。", 403)
    runs = _current(
        s,
        ctx,
        pid,
        VerificationRunCurrent,
        "run_id",
        "run_revision",
        VerificationRunVersion,
        project_id,
    )
    issues = _current(
        s,
        ctx,
        pid,
        QualityIssueCurrent,
        "issue_id",
        "issue_revision",
        QualityIssueVersion,
        project_id,
    )
    changes = _current(
        s, ctx, pid, ChangeCurrent, "change_id", "revision", ChangeRequestVersion, project_id
    )
    builds = {}
    for row in runs:
        if row.build_id not in builds:
            build = s.get(Build, row.build_id)
            builds[row.build_id] = build.name if build is not None else "试制轮次"
    test_runs = []
    for row in sorted(runs, key=lambda value: str(value.run_id)):
        result = (row.run_snapshot or {}).get("result")
        state = RUN_STATES.get(row.status, "状态待核对")
        test_runs.append(
            {
                "id": str(row.run_id),
                "revision": row.revision,
                "status": row.status,
                "label": f"{builds[row.build_id]} · 测试 · {state}"
                + (f" · {RUN_RESULTS[result]}" if result in RUN_RESULTS else ""),
            }
        )
    residuals = [
        {
            "kind": "issue",
            "id": str(row.issue_id),
            "revision": row.revision,
            "status": row.status,
            "label": f"问题 · {_title(row.issue_snapshot, '未命名问题')} · "
            f"{ISSUE_STATES.get(row.status, '状态待核对')}",
        }
        for row in sorted(issues, key=lambda value: str(value.issue_id))
        if row.status not in {"closed", "merged"} and not row.issue_snapshot.get("merged_into")
    ] + [
        {
            "kind": "change",
            "id": str(row.change_id),
            "revision": row.revision,
            "status": row.status,
            "label": f"变更 · {_title(row.request_snapshot, '未命名变更')} · "
            f"{CHANGE_STATES.get(row.status, '状态待核对')}",
        }
        for row in sorted(changes, key=lambda value: str(value.change_id))
        if row.status != "closed"
    ]
    return {"project_id": str(project_id), "test_runs": test_runs, "residuals": residuals}

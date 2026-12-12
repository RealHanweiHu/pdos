"""P252 item 3 / P265 (D824): a formal test failure nobody has raised as a quality issue.

Deterministic and read-only: the run's current version is failed and at least one of its
failed measurements has no quality issue mapped to it yet. The prompt goes to the run's
owner, who opens the run's failures on the quality page and raises the issue there as a
named person (the quality slice stays human-only; nothing is created for them). It leaves
by itself once every failure has an issue, or the run is no longer failed.
"""

from sqlalchemy import String, and_, case, cast, column, exists, func, literal, select
from sqlalchemy.dialects.postgresql import JSONB

from pdos_next.core import models as registered_models  # noqa: F401 -- registry first
from pdos_next.domain.my_work.attention_common import columns
from pdos_next.domain.quality.execution.models import QualityFailureMap
from pdos_next.domain.verification.launch.models import (
    VerificationRunCurrent,
    VerificationRunVersion,
)
from pdos_next.domain.verification.results.current_pairs import current_pairs

KIND = "test_failure_untracked"


def queries(ctx, queue=None):
    if queue not in (None, "decide"):
        return ()
    run, current, mapped = VerificationRunVersion, VerificationRunCurrent, QualityFailureMap
    computed = run.run_snapshot["computed_results"]
    results = (
        func.jsonb_array_elements(
            case(
                (func.jsonb_typeof(computed) == "array", computed),
                else_=cast(literal("[]"), JSONB),
            )
        )
        .table_valued(column("value", JSONB))
        .render_derived()
        .alias("computed_result")
    )
    untracked = (
        select(func.count())
        .select_from(results)
        .where(
            results.c.value["result"].astext == "fail",
            exists(
                select(1)
                .where(
                    current_pairs.c.run_version_id == run.id,
                    cast(current_pairs.c.measurement_id, String)
                    == results.c.value["measurement_id"].astext,
                )
                .correlate(run, results)
            ),
            ~exists(
                select(literal(1)).where(
                    mapped.tenant_id == run.tenant_id,
                    mapped.product_id == run.product_id,
                    mapped.failure["run"]["id"].astext == cast(run.run_id, String),
                    mapped.failure["measurement_id"].astext
                    == results.c.value["measurement_id"].astext,
                )
            ),
        )
        .correlate(run)
        .scalar_subquery()
    )
    query = (
        select(
            *columns(
                key=literal(KIND + ":") + cast(run.run_id, String),
                kind=KIND,
                queue="decide",
                tenant_id=run.tenant_id,
                source_id=run.run_id,
                version_id=run.id,
                revision=run.revision,
                category_id=run.category_id,
                product_id=run.product_id,
                project_id=run.project_id,
                recorded_at=run.created_at,
                title=literal("测试未通过：")
                + cast(untracked, String)
                + literal(" 项失败还没有建质量问题"),
                reason=literal(
                    "正式测试的失败项应登记为质量问题。打开本次测试的失败清单，逐项一键建问题；"
                    "全部建好后这条提醒自动消失。系统规则，不调用模型，不替你建。"
                ),
                state=run.status,
                responsible_id=ctx.requester_id,
                responsibility="verification_run_owner",
                target="project",
                details=func.jsonb_build_object(
                    "view",
                    "quality",
                    "run_id",
                    cast(run.run_id, String),
                    "build_id",
                    cast(run.build_id, String),
                    "failures",
                    untracked,
                    "rule",
                    KIND,
                    "model_calls",
                    False,
                ),
            )
        )
        .select_from(current)
        .join(
            run,
            and_(
                run.tenant_id == current.tenant_id,
                run.product_id == current.product_id,
                run.id == current.run_version_id,
            ),
        )
        .where(
            current.tenant_id == ctx.tenant_id,
            run.owner_id == ctx.requester_id,
            run.run_snapshot["result"].astext == "fail",
            untracked > 0,
        )
    )
    return (query,)

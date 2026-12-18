"""Business-flow review 12-16, gap 4 (P293): a design change before the first build.

With an engineering configuration in use and no build yet, a team that only has a design review
conclusion (or a customer change document) records it as feedback with the ``design_review``
(or ``customer``) channel and kind ``change_request``, locates it to the configuration in use and
starts a change request from it. No quality issue or test run is invented on the way.
"""

# ruff: noqa: F811 -- named pytest fixtures are resolved by pytest.

import pytest
from knowledge.pg.test_publication import (  # noqa: F401 -- explicit fixture dependencies
    command,
    configuration,
    definition,
    knowledge_work,
    project,
    register,
    send,
)
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from pdos_next.domain.builds.models import Build
from pdos_next.domain.quality.execution.models import QualityIssueVersion
from pdos_next.domain.quality.field_feedback.schemas import CREATE, LOCATE
from pdos_next.domain.verification.launch.models import VerificationRunVersion
from quality.field_feedback_pg.test_field_chain import (
    PURPOSE,
    authorize_change,
    change_payload,
    confirmed,
    prepare,
)


@pytest.mark.parametrize("channel", ["design_review", "customer"])
def test_design_change_starts_from_a_located_change_request_before_any_build(
    knowledge_work, channel
):
    work = knowledge_work
    authorize_change(work)
    with Session(work.setup.admin) as s:
        builds = s.scalar(
            select(func.count()).select_from(Build).where(Build.project_id == work.project_id)
        )
        invented = [
            s.scalar(select(func.count()).select_from(model))
            for model in (QualityIssueVersion, VerificationRunVersion)
        ]
    assert builds == 0  # The window the review found: configuration in use, nothing built.
    source = register(
        work,
        "设计评审纪要" if channel == "design_review" else "客户变更通知",
        "第 3 条：进水口螺纹由 G1/2 改为 G3/4，图纸 A2 版同步更新。",
    )
    intake, _ = prepare(
        work,
        command(
            work,
            CREATE,
            {
                "visibility": "private",
                "title": "进水口螺纹规格调整",
                "description": "评审结论要求修改进水口螺纹规格。",
                "channel": channel,
                "feedback_kind": "change_request",
                "received_at": work.at.isoformat(),
                "reported": {"product_label": "Pump"},
                "purpose": PURPOSE,
                "sources": [source],
                "reason": "登记设计变更的原始依据",
            },
        ),
    )
    created = send(work, intake)
    assert created.status_code == 200, created.text
    feedback_id = created.json()["result"]["feedback_id"]
    locate, _ = prepare(
        work,
        command(
            work,
            LOCATE,
            {
                "feedback": {"id": feedback_id, "revision": 1},
                "project_id": str(work.project_id),
                "engineering_configuration": {
                    "id": work.config["engineering"]["subject_id"],
                    "revision": 1,
                },
                "batch": None,
                "sources": [source],
                "reason": "评审针对的是当前在用的工程配置",
            },
        ),
    )
    confirmed(work, locate)
    change, _ = prepare(
        work,
        command(
            work,
            "change.request.create",
            change_payload({"id": feedback_id, "revision": 2}, source, title="进水口螺纹设计变更"),
        ),
        change=True,
    )
    saved = send(work, change)
    assert saved.status_code == 200, saved.text
    with Session(work.setup.admin) as s:
        assert [
            s.scalar(select(func.count()).select_from(model))
            for model in (QualityIssueVersion, VerificationRunVersion)
        ] == invented

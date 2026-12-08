"""P265 (D824): a failed formal test without its quality issue prompts the run owner.

Deterministic and read-only; it leaves once each failure has its issue (raised by the
named person on the quality page, never created for them).
"""

# ruff: noqa: F401,F811 -- explicit imports register the existing real fixture tree

from builds.test_resource_dependency_execution import engines

from pdos_next.core.database import tenant_session
from pdos_next.domain.verification.launch.models import VerificationRunVersion
from quality.execution.fixtures import (
    accepted_work,
    create_issue,
    known_configuration,
    launch_work,
    operational_work,
    publish_policy,
    quality_work,
    ready_work,
    results_work,
)


def _prompts(work):
    response = work.quality.client.get(
        "/v1/personal/attention",
        headers=work.quality.headers,
        params={"queue": "decide", "page_size": 100},
    )
    assert response.status_code == 200, response.text
    return [
        item
        for item in response.json()["items"]
        if item["kind"] == "test_failure_untracked"
        and item["source"]["id"] == str(work.failure_run.id)
    ]


def test_untracked_failures_prompt_the_run_owner_until_each_has_its_issue(quality_work):
    work = quality_work
    with tenant_session(
        work.setup.engine,
        work.setup.tenant,
        actor_id=work.quality.ctx.actor_id,
        requester_id=work.quality.ctx.requester_id,
    ) as session:
        owner = session.get(VerificationRunVersion, work.failure_run_version_id).owner_id
    assert owner == work.quality.ctx.requester_id
    failures = len(work.failure_run.computed_results)
    [prompt] = _prompts(work)
    assert prompt["details"]["failures"] == failures
    assert prompt["details"]["model_calls"] is False
    assert prompt["title"] == f"测试未通过：{failures} 项失败还没有建质量问题"
    publish_policy(work)
    for index in range(failures):
        create_issue(work, index)
        left = _prompts(work)
        if index + 1 < failures:
            assert left[0]["details"]["failures"] == failures - index - 1
    assert _prompts(work) == []

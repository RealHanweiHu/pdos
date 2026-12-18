"""Business-flow review 12-16, gap 2: the first CAPA verification rule is offered on the page.

After actions are completed and the root cause is decided, the facts read offers the fixed issue
version, the failed samples and the policy minimum (``rule_setup``), so the quality page can
start a rule. ``named_rule.confirm`` only fixes rules for real (non-synthetic) issues; the
followup fixture builds a synthetic chain, so here the confirmation is refused at the fixed
anchor. The real positive path still needs a real-nature chain (see the checklist).
"""

# ruff: noqa: F811 -- named pytest fixtures are resolved by pytest.

from datetime import timedelta
from uuid import uuid4

from builds.start.test_transactions import import_authority
from projects.test_project_first_plan import accepted
from verification.handoff.fixtures import artifact

from pdos_next.core.models import now
from pdos_next.domain.quality.capa import fact_commands
from quality.followup_transactions.fixtures import (  # noqa: F401  (fixtures)
    accepted_work,
    complete_command,
    exact_source,
    fixed_issue,
    followup_integration_contract,
    followup_work,
    known_configuration,
    launch_work,
    operational_work,
    quality_work,
    ready_work,
    results_work,
    root_command,
)

RULE_TEXT = "\n".join(
    [
        "检验方法：按 WI-QA-12 在额定负载下连续运行 2 小时并记录温升",
        "判定标准：温升不超过 45K 且无异响",
        "抽样方法：每个整改后批次抽取失败同型号样件",
        "样件识别：按失败记录中的样件编号核对铭牌",
    ]
)


def _facts(work):
    base = f"/v1/categories/{work.setup.category}/products/{work.setup.product}"
    response = work.quality.client.get(
        base + "/capa-facts", headers=work.quality.headers, params={"issue_id": str(work.issue_id)}
    )
    assert response.status_code == 200, response.text
    return response.json()


def _confirm(work, setup, binding):
    ref = artifact(work.quality, RULE_TEXT, "整改验证规则依据")
    lines = [exact_source(work, ref, line=n).model_dump(mode="json") for n in (1, 2, 3, 4)]
    at = now()
    body = {
        "issue_id": binding["issue_id"],
        "expected_issue_revision": binding["current_issue"]["revision"],
        "capa_id": binding["capa_id"],
        "origin": setup["origin"],
        "method": lines[0],
        "criterion": lines[1],
        "sampling": {
            "targets": [
                {
                    "key": target["key"],
                    "kind": target["kind"],
                    "ref": target["ref"],
                    "actual_configuration": target["actual_configuration"],
                    "identity_sources": [lines[3]],
                }
                for target in setup["targets"]
            ],
            "minimum_records": setup["minimum_records"],
            "sampling_method": lines[2],
            "acceptance": lines[1],
            "observation_from": (at + timedelta(minutes=1)).isoformat(),
            "observation_until": (at + timedelta(days=7)).isoformat(),
            "require_named_review": True,
            "require_run_review": True,
            "require_disposition": True,
        },
        "valid_until": (at + timedelta(days=90)).isoformat(),
        "sources": lines,
        "reason": "整改完成后按作业指导书确认复验口径",
        "visibility": binding["visibility"],
        "idempotency_key": str(uuid4()),
    }
    base = f"/v1/categories/{work.setup.category}/products/{work.setup.product}"
    return work.quality.client.post(
        base + "/capa-facts/confirm-rule", headers=work.quality.headers, json=body
    )


def _finish_actions(work):
    accepted(work.quality, complete_command(work, (0, 1)))
    accepted(work.quality, root_command(work))
    assert fixed_issue(work).status == "awaiting_verification"


def test_rule_setup_offers_the_fixed_issue_failed_samples_and_policy_minimum(followup_work):
    work = followup_work
    _finish_actions(work)
    ops = [
        fact_commands.RULE_OPERATION,
        fact_commands.OBSERVATION_OPERATION,
        fact_commands.REVIEW_OPERATION,
    ]
    for kind in ("duty", "qualification"):
        import_authority(
            work,
            "quality",
            kind,
            subject_id=str(work.quality.human),
            operations=ops,
            external_id=f"first-rule-{kind}-{work.issue_id}",
        )
    before = _facts(work)
    assert before["rules"] == []
    setup = before["rule_setup"]
    assert setup["origin"]["id"] == before["binding"]["current_issue"]["id"]
    assert setup["targets"] and all(t["kind"] == "sample" for t in setup["targets"])
    assert setup["authority"]["authorized"] is True
    assert setup["minimum_records"] >= 1

    assert setup["policy_ready"] is True
    issue = fixed_issue(work)
    failed = {f["sample"]["id"] for f in issue.issue_snapshot["failures"]}
    assert {t["ref"]["id"] for t in setup["targets"]} == failed
    assert setup["origin"]["snapshot_sha256"] == issue.snapshot_sha256

    # The page's body is well formed; a synthetic origin is refused at the fixed anchor.
    response = _confirm(work, setup, before["binding"])
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["reason"] == "FACT_FIXED_ANCHOR_REQUIRED"
    assert _facts(work)["rules"] == []


def test_rule_setup_without_quality_duty_is_refused(followup_work):
    work = followup_work
    _finish_actions(work)
    before = _facts(work)
    setup = before["rule_setup"]
    assert setup is not None and setup["authority"]["authorized"] is False
    assert setup["missing"]
    response = _confirm(work, setup, before["binding"])
    assert response.status_code in {403, 409}, response.text
    assert _facts(work)["rules"] == []

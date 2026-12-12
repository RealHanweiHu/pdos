# ruff: noqa: F811 -- pytest imports fixtures by name
"""P277 D954 + B-22 + H3 real-PG verification: a project must not get stuck at its final gate."""

import json
from types import SimpleNamespace as NS
from uuid import UUID, uuid4

import pytest
from g0_fixture import add_category_human, create_g0_project
from manufacturing.preparation import publication_pg_helpers as upstream
from manufacturing.preparation.publication_pg_helpers import publication_case  # noqa: F401
from manufacturing.release_policy_transactions.test_decisions import (
    authorize,
    fixed,
    inputs,
)
from manufacturing.release_policy_transactions.test_decisions import (
    send as release_send,
)
from manufacturing.release_policy_transactions.test_decisions import (
    source as release_source,
)
from originals.test_original_security import security_work as original_security_work  # noqa: F401
from sqlalchemy import text
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.domain.builds.configurations.models import EngineeringConfiguration
from pdos_next.domain.manufacturing.release.policy_owner import ActualReleasePolicyOwner
from pdos_next.domain.projects.governance.service import _framework_template
from pdos_next.domain.projects.models import PlanProposal, PlanRevision
from pdos_next.domain.projects.npi.rules import Framework, applicable, path_for
from pdos_next.domain.projects.npi.starter import starter
from projects.npi.test_pump_project_pg import framework_command
from projects.test_project_first_plan import accepted, cmd, post
from projects.test_project_governance import get as get_governance
from projects.work_pg.test_workflow import (
    ACCEPT,
    ASSIGN,
    CREATE,
    REVIEW,
    START,
    SUBMIT,
    clock_fields,
    execute,
    work,  # noqa: F401
)
from projects.work_pg.test_workflow import (
    payload as task_payload,
)
from projects.work_pg.test_workflow import (
    task as find_task,
)


def _gov_cmd(
    setup,
    project_id,
    operation,
    gov_rev,
    reads,
    *,
    project_rev=1,
    reason="P277 D954 合成阶段治理核对办理",
    **fields,
):
    command = cmd(
        setup,
        operation,
        {
            "project_id": str(project_id),
            "expected_project_revision": project_rev,
            "expected_governance_revision": gov_rev,
            "reason": reason,
            **fields,
        },
    )
    command["source_read_set"] = reads
    return command


def _reads_of(gov):
    return gov["gate"]["required_source_read_set"]


def _gov_for_product(setup, product_id, project_id):
    response = setup.client.get(
        f"/v1/categories/{setup.category}/products/{product_id}/projects/{project_id}/governance",
        headers=setup.headers,
    )
    assert response.status_code == 200, response.text
    return response.json()


def _gov_cmd_for_product(
    setup,
    product_id,
    project_id,
    operation,
    gov_rev,
    reads,
    *,
    project_rev=1,
    reason="P277 D954 合成阶段治理核对办理",
    **fields,
):
    command = _gov_cmd(
        setup,
        project_id,
        operation,
        gov_rev,
        reads,
        project_rev=project_rev,
        reason=reason,
        **fields,
    )
    command["product_id"] = str(product_id)
    return command


def cosign_required_risks(setup, product_id, project_id, gov):
    """Sign through the other member's own scoped HTTP session, never on their behalf."""
    keys = [
        c["check_key"]
        for c in gov["decision"]["conditions"]
        if c.get("cosign_required") and not c.get("cosignature")
    ]
    headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    sign = _gov_cmd_for_product(
        setup,
        product_id,
        project_id,
        "work.stage.risk.cosign",
        gov["revision"],
        _reads_of(gov),
        project_rev=gov["project_revision"],
        check_keys=keys,
        review={key: gov["review"][key] for key in ("id", "revision")},
        reason="核对所选检查项并会签风险",
    )
    saved = setup.client.post(
        f"/v1/categories/{setup.category}/commands", headers=headers, json=sign
    )
    assert saved.status_code == 200, saved.text
    return _gov_for_product(setup, product_id, project_id)


def test_release_condition_follows_current_revision_and_unmet_baseline_blocks_final_stage(
    publication_case,
):
    """Current release satisfies its condition; an unmet baseline still blocks final approval."""
    work_case, setup = publication_case, publication_case.setup
    upstream.import_authority(work_case, setup.human)
    upstream.save_drafts(work_case)
    pub_cmd, _ = upstream.prepare_publication(work_case, upstream.publication_payload(work_case))
    pub_resp = post(setup, pub_cmd)
    assert pub_resp.status_code == 200, pub_resp.text
    publication = upstream.publication(work_case, pub_resp.json())

    with upstream.session(work_case) as s:
        engineering = s.get(
            EngineeringConfiguration, UUID(work_case.config["engineering"]["subject_id"])
        )
        configuration = {
            "definition": {
                "id": str(engineering.definition_id),
                "revision": engineering.definition_revision,
            },
            "engineering_configuration": {
                "id": str(engineering.id),
                "revision": engineering.revision,
            },
            "manufacturing_configuration": work_case.process_ref,
        }
    scope = {
        "quantity": None,
        "unit": None,
        "lots": [],
        "site": "SYN-INTERNAL-LAB",
        "lines": [],
        "regions": ["CN"],
    }
    document = {"kind": "artifact", "id": work_case.document_source, "revision": 1}
    publication_ref = {
        "kind": "manufacturing_publication",
        "id": publication["id"],
        "revision": publication["revision"],
    }
    package_payload = {
        "project_id": str(work_case.project_id),
        "subject_config": configuration,
        "release_scope": scope,
        "purpose": work_case.purpose,
        "manufacturing_publication": {"id": publication["id"], "revision": publication["revision"]},
        "documents": [document],
        "sources": [release_source(work_case.document_source, upstream.LINES[0])],
        "visibility": "category",
        "reason": "Fixed v1 release package without policy yet",
    }
    v1_cmd, v1_inputs = inputs(work_case, "release.package.assemble", package_payload)
    assert v1_inputs["assessments"]["engineering"]["state"] == "UNKNOWN"
    v1_resp = release_send(work_case, v1_cmd)
    assert v1_resp.status_code == 200, v1_resp.text
    pkg_v1 = fixed(work_case, v1_resp.json()["subject_id"])

    # Adopt small-change@1: planning -> design (middle) -> dvt (final)
    gov = get_governance(setup, work_case.project_id)
    accepted(
        setup,
        _gov_cmd(
            setup,
            work_case.project_id,
            "work.stage.adopt",
            gov["revision"],
            _reads_of(gov),
            template="small-change@1",
        ),
    )

    # Stage 1 (planning): submit and pass with condition 'baseline'
    gov = get_governance(setup, work_case.project_id)
    assert gov["current_stage"]["key"] == "planning"
    rev1, _ = accepted(
        setup,
        _gov_cmd(
            setup,
            work_case.project_id,
            "work.stage.review.submit",
            gov["revision"],
            _reads_of(gov),
            stage_id=gov["current_stage"]["id"],
        ),
    )
    gov = get_governance(setup, work_case.project_id)
    plan_conds = [
        {
            "check_key": c["check_key"],
            "owner_id": c["owner_id"],
            "due_date": c["due_date"],
        }
        for c in gov["decision"]["conditions"]
    ]
    assert [c["check_key"] for c in plan_conds] == ["baseline"]
    accepted(
        setup,
        _gov_cmd(
            setup,
            work_case.project_id,
            "work.stage.decide",
            gov["revision"],
            _reads_of(gov),
            review={"id": rev1["subject_id"], "revision": rev1["subject_revision"]},
            outcome="approved",
            conditions=plan_conds,
        ),
    )

    # Stage 2 (design - middle stage): bind pkg_v1, pass with conditions (engineering + baseline)
    gov = get_governance(setup, work_case.project_id)
    assert gov["current_stage"]["key"] == "design"
    design_reads = [
        *gov["gate"]["required_source_read_set"],
        *v1_cmd["source_read_set"],
    ]
    dedup_reads = list({r["artifact_id"]: r for r in design_reads}.values())
    rev2, _ = accepted(
        setup,
        _gov_cmd(
            setup,
            work_case.project_id,
            "work.stage.review.submit",
            gov["revision"],
            dedup_reads,
            stage_id=gov["current_stage"]["id"],
            release_package={"id": pkg_v1["id"], "revision": pkg_v1["revision"]},
        ),
    )
    gov = get_governance(setup, work_case.project_id)
    design_conds = [
        {
            "check_key": c["check_key"],
            "owner_id": c["owner_id"],
            "due_date": c["due_date"],
        }
        for c in gov["decision"]["conditions"]
    ]
    assert "engineering" in {c["check_key"] for c in design_conds}
    accepted(
        setup,
        _gov_cmd(
            setup,
            work_case.project_id,
            "work.stage.decide",
            gov["revision"],
            _reads_of(gov),
            review={"id": rev2["subject_id"], "revision": rev2["subject_revision"]},
            outcome="approved",
            conditions=design_conds,
        ),
    )

    # Now on Stage 3 (dvt - final stage): both carried conditions are UNKNOWN
    gov = get_governance(setup, work_case.project_id)
    assert gov["current_stage"]["key"] == "dvt"
    carried_by_check = {
        c["ref"]["check_key"]: c for c in gov["gate"]["checks"] if c["key"].startswith("condition:")
    }
    assert carried_by_check["engineering"]["state"] == "UNKNOWN"
    assert carried_by_check["baseline"]["state"] == "UNKNOWN"

    # Publish release policy, assemble pkg_v2 (same series), approve engineering + manufacturing
    authorize(
        work_case,
        setup.human,
        "engineering",
        ["release.policy.import", "release.engineering.approve"],
    )
    authorize(work_case, setup.peer, "manufacturing", ["release.manufacturing.approve"])
    policy = {
        "schema_version": "pdos-release-policy-v1",
        "scope": {
            "tenant_id": str(setup.tenant),
            "product_id": str(setup.product),
            "project_id": str(work_case.project_id),
        },
        "category_id": str(setup.category),
        "subject_config": configuration,
        "release_scope": scope,
        "purpose": work_case.purpose,
        "policy_version": "synthetic-d954-v1",
        "publisher_id": str(setup.human),
        "owner_id": str(setup.human),
        "visibility": "category",
        "nature": "synthetic",
        "status": "active",
        "valid_from": None,
        "valid_until": None,
        "rules": [
            {
                "id": key,
                "version": "1",
                "discipline": discipline,
                "scope": scope,
                "applicable_if": {"op": "always"},
                "predicate": {"op": op, "ref": ref},
                "required_evidence": [ref],
                "freshness": "current",
                "severity": "required",
                "responsible_role": discipline,
                "waivable": False,
                "allowed_purpose": [work_case.purpose],
            }
            for key, discipline, op, ref in [
                ("engineering.fixed_document", "engineering", "document_present", document),
                (
                    "manufacturing.fixed_publication",
                    "manufacturing",
                    "manufacturing_publication_present",
                    publication_ref,
                ),
            ]
        ],
    }
    policy_line = json.dumps(policy, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    policy_artifact = upstream.register_text(setup, "Synthetic D954 release policy", policy_line)
    policy_owner = ActualReleasePolicyOwner(setup.engine)
    with upstream.session(work_case) as s:
        policy_owner.import_policy(
            s,
            setup.ctx,
            setup.product,
            {
                "project_id": str(work_case.project_id),
                "source": release_source(policy_artifact, policy_line),
                "expected_previous": None,
                "reason": "Publish synthetic D954 policy",
            },
            command_id=uuid4(),
            request_key=str(uuid4()),
        )

    v2_payload = {
        **package_payload,
        "previous": {"id": pkg_v1["id"], "revision": pkg_v1["revision"]},
        "reason": "Assemble v2 release package with active policy",
    }
    v2_cmd, _ = inputs(work_case, "release.package.assemble", v2_payload)
    v2_resp = release_send(work_case, v2_cmd)
    assert v2_resp.status_code == 200, v2_resp.text
    pkg_v2 = fixed(work_case, v2_resp.json()["subject_id"])

    decision_payload = {
        "package": {"id": pkg_v2["id"], "revision": pkg_v2["revision"]},
        "release_scope": scope,
        "purpose": work_case.purpose,
        "expiry": None,
        "sources": [release_source(policy_artifact, policy_line)],
        "reason": "Named approval for D954 v2 release package",
    }
    for discipline, actor in [("engineering", setup.human), ("manufacturing", setup.peer)]:
        op_name = f"release.{discipline}.approve"
        dec_cmd, _ = inputs(work_case, op_name, decision_payload, actor)
        preview = release_send(work_case, dec_cmd, actor=actor, preview=True)
        assert preview.status_code == 200, preview.text
        approved = release_send(work_case, preview.json()["command"], actor=actor)
        assert approved.status_code == 200, approved.text

    # 1) Rechecking carried condition bound to pkg_v1 now counts pkg_v2 (current effective revision)
    gov = get_governance(setup, work_case.project_id)
    carried_by_check = {
        c["ref"]["check_key"]: c for c in gov["gate"]["checks"] if c["key"].startswith("condition:")
    }
    assert carried_by_check["engineering"]["state"] == "READY"
    assert carried_by_check["baseline"]["state"] == "UNKNOWN"

    # P278: a baseline cannot be waived.
    baseline_cond_key = carried_by_check["baseline"]["key"]
    # Non-owner (peer) cannot resolve a condition
    peer_cmd = _gov_cmd(
        setup,
        work_case.project_id,
        "work.stage.condition.resolve",
        gov["revision"],
        _reads_of(gov),
        condition_key=baseline_cond_key,
        action="waive",
        reason="非负责人尝试豁免",
    )
    peer_resp = setup.client.post(
        f"/v1/categories/{setup.category}/commands/preview",
        headers={"Authorization": f"Bearer {setup.tokens[setup.peer]}"},
        json=peer_cmd,
    )
    assert peer_resp.status_code == 403, peer_resp.text

    for action in ("close", "waive"):
        denied = post(
            setup, {**peer_cmd, "payload": {**peer_cmd["payload"], "action": action}}, True
        )
        assert denied.status_code == 422 and "阶段决定" in denied.text, denied.text
    close = _gov_cmd(
        setup,
        work_case.project_id,
        "work.stage.condition.resolve",
        gov["revision"],
        _reads_of(gov),
        condition_key=carried_by_check["engineering"]["key"],
        action="close",
        reason="已核对当前工程放行签署",
    )
    receipt = post(setup, close)
    assert receipt.status_code == 200, receipt.text
    gov = get_governance(setup, work_case.project_id)
    duplicate = {
        **close,
        "command_id": str(uuid4()),
        "idempotency_key": str(uuid4()),
        "payload": {**close["payload"], "expected_governance_revision": gov["revision"]},
    }
    assert post(setup, duplicate, True).status_code == 409

    # The final stage still needs the actual baseline after the release has been satisfied.
    dvt_reads = list(
        {
            r["artifact_id"]: r
            for r in [*gov["gate"]["required_source_read_set"], *v2_cmd["source_read_set"]]
        }.values()
    )
    rev3, _ = accepted(
        setup,
        _gov_cmd(
            setup,
            work_case.project_id,
            "work.stage.review.submit",
            gov["revision"],
            dvt_reads,
            stage_id=gov["current_stage"]["id"],
            release_package={"id": pkg_v2["id"], "revision": pkg_v2["revision"]},
        ),
    )
    gov = get_governance(setup, work_case.project_id)
    assert gov["decision"]["open_checks"] == 1
    final = _gov_cmd(
        setup, work_case.project_id, "work.stage.decide", gov["revision"], _reads_of(gov),
        review={"id": rev3["subject_id"], "revision": rev3["subject_revision"]}, outcome="approved",
    )
    assert post(setup, final, True).status_code == 409
    assert not gov["completed"]


def test_d954_redline_condition_cannot_be_waived_or_closed_unsatisfied(setup, engines):
    """Both redlines and mandatory non-redline outcomes retain their evidence requirement."""
    admin, _, _ = engines
    with Session(admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human, active=True))
    inflator_doc = starter("new_product", "portable_inflator")
    draft, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.draft",
            {
                "project_type": "new_product",
                "expected_framework_revision": 0,
                "framework": inflator_doc,
                "reason": "D954 合成：采用便携充气泵框架测试红线条件守卫",
            },
        ),
    )
    published, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.publish",
            {
                "project_type": "new_product",
                "expected_framework_revision": 1,
                "framework_id": draft["subject_id"],
                "action": "publish",
                "reason": "D954 合成：发布便携充气泵框架",
            },
        ),
    )
    project = create_g0_project(setup)
    root = (
        f"/v1/categories/{setup.category}/products/{project.product_id}"
        f"/projects/{project.project_id}"
    )
    npi = setup.client.get(root + "/npi", headers=setup.headers).json()
    # Build a valid plan covering every required outcome for the published framework (one task per
    # (stage, role) so OUTCOME_ROLE_MISMATCH never triggers, and omit durations so no unsupported
    # estimate is claimed).
    tasks, basis, milestones = [], {}, {}
    def_ref = next(item["ref"] for item in npi["sources"] if item["ref"]["kind"] == "definition")
    for stage in npi["stages"]:
        outcomes = [o for o in npi["outcomes"] if o["stage"] == stage["key"]]
        by_role = {}
        for o in outcomes:
            by_role.setdefault(o["role"], []).append(o)
        if not by_role:
            key = "task_" + stage["key"]
            tasks.append({"key": key, "title": stage["name"], "discipline": "npi"})
            basis[key] = {
                "role": "product_manager",
                "deliverable": stage["name"],
                "outcome_keys": [],
                "sources": [def_ref],
            }
            milestones[stage["key"]] = key
            continue
        stage_keys = []
        for role_key, role_outcomes in by_role.items():
            key = f"task_{stage['key']}_{role_key}"
            stage_keys.append(key)
            tasks.append({"key": key, "title": role_outcomes[0]["name"], "discipline": "npi"})
            basis[key] = {
                "role": role_key,
                "deliverable": role_outcomes[0]["name"],
                "outcome_keys": [o["key"] for o in role_outcomes],
                "sources": [
                    {
                        "kind": "framework_outcome",
                        "id": published["subject_id"],
                        "revision": 2,
                        "key": o["key"],
                    }
                    for o in role_outcomes
                ],
            }
        if len(stage_keys) == 1:
            milestones[stage["key"]] = stage_keys[0]
        else:
            gate_key = f"gate_{stage['key']}"
            tasks.append(
                {
                    "key": gate_key,
                    "title": stage["node"],
                    "discipline": "npi",
                    "depends_on": stage_keys,
                }
            )
            basis[gate_key] = {
                "role": "product_manager",
                "deliverable": stage["node"],
                "outcome_keys": [],
                "sources": [def_ref],
            }
            milestones[stage["key"]] = gate_key
    plan_cmd = cmd(
        setup,
        "work.plan.apply",
        {
            "project_id": str(project.project_id),
            "expected_project_revision": 1,
            "draft": {
                "project_id": str(project.project_id),
                "expected_project_revision": 1,
                "reason": "D954 合成计划",
                "schedule": {
                    "start": "2026-11-16T01:00:00Z",
                    "tasks": tasks,
                    "calendar": {
                        "version": "ignored",
                        "timezone": "UTC",
                        "working_weekdays": [0],
                        "intervals": [{"start_minute": 0, "end_minute": 60}],
                    },
                },
                "npi": {
                    "framework_id": published["subject_id"],
                    "framework_revision": 2,
                    "tasks": basis,
                    "milestones": milestones,
                },
            },
        },
    )
    plan_cmd["product_id"] = str(project.product_id)
    accepted(setup, plan_cmd)

    # Adopt framework, pass planning with conditions including redline cell_supplier_review
    # (or if risk attrs aren't set on G0 def, check which redline or patch risk attr first!)
    gov = _gov_for_product(setup, project.product_id, project.project_id)
    accepted(
        setup,
        _gov_cmd_for_product(
            setup,
            project.product_id,
            project.project_id,
            "work.stage.adopt",
            gov["revision"],
            _reads_of(gov),
            project_rev=gov["project_revision"],
            template="framework",
        ),
    )

    # Walk to pvt -> mp so permanent redline eol_test_capability (unconditional) is carried,
    # alongside non-redline yield_report. Every portable_inflator project has both on pvt.
    for expected_stage in ("planning", "design", "tooling", "tool_trial", "certification", "pvt"):
        gov = _gov_for_product(setup, project.product_id, project.project_id)
        assert gov["current_stage"]["key"] == expected_stage
        rev, _ = accepted(
            setup,
            _gov_cmd_for_product(
                setup,
                project.product_id,
                project.project_id,
                "work.stage.review.submit",
                gov["revision"],
                _reads_of(gov),
                project_rev=gov["project_revision"],
                stage_id=gov["current_stage"]["id"],
            ),
        )
        gov = _gov_for_product(setup, project.product_id, project.project_id)
        if any(c.get("cosign_required") for c in gov["decision"]["conditions"]):
            gov = cosign_required_risks(setup, project.product_id, project.project_id, gov)
        conds = [
            {
                "check_key": c["check_key"],
                "owner_id": c["owner_id"],
                "due_date": c["due_date"],
                **(
                    {"risk_reason": "逐项确认该红线缺口，带入下阶段复核"}
                    if c.get("risk_required")
                    else {}
                ),
            }
            for c in gov["decision"]["conditions"]
        ]
        if gov["decision"]["baseline_plan"] and "baseline" not in {c["check_key"] for c in conds}:
            conds.append(
                {
                    "check_key": "baseline",
                    "owner_id": str(setup.human),
                    "due_date": conds[0]["due_date"],
                }
            )
        accepted(
            setup,
            _gov_cmd_for_product(
                setup,
                project.product_id,
                project.project_id,
                "work.stage.decide",
                gov["revision"],
                _reads_of(gov),
                project_rev=gov["project_revision"],
                review={"id": rev["subject_id"], "revision": rev["subject_revision"]},
                outcome="approved",
                conditions=conds,
            ),
        )

    # Now on mp (final stage): eol_test_capability is a carried RED-LINE condition;
    # initial_bom_suppliers (or yield_report) is a carried NON-REDLINE condition.
    gov = _gov_for_product(setup, project.product_id, project.project_id)
    assert gov["current_stage"]["key"] == "mp"
    carried_by_check = {
        c["ref"]["check_key"]: c for c in gov["gate"]["checks"] if c["key"].startswith("condition:")
    }
    assert "eol_test_capability" in carried_by_check
    assert "yield_report" in carried_by_check
    redline_key = carried_by_check["eol_test_capability"]["key"]
    normal_key = carried_by_check["yield_report"]["key"]

    # Attempting to WAIVE a red-line condition must be rejected (422)
    waive_redline = _gov_cmd_for_product(
        setup,
        project.product_id,
        project.project_id,
        "work.stage.condition.resolve",
        gov["revision"],
        _reads_of(gov),
        project_rev=gov["project_revision"],
        condition_key=redline_key,
        action="waive",
        reason="试图绕过红线约束豁免 EOL 测试能力",
    )
    resp = post(setup, waive_redline, True)
    assert resp.status_code == 422, resp.text

    # Attempting to CLOSE an unsatisfied red-line condition must also be rejected (422)
    close_redline = _gov_cmd_for_product(
        setup,
        project.product_id,
        project.project_id,
        "work.stage.condition.resolve",
        gov["revision"],
        _reads_of(gov),
        project_rev=gov["project_revision"],
        condition_key=redline_key,
        action="close",
        reason="试图以关闭绕过未满足的红线条件",
    )
    resp = post(setup, close_redline, True)
    assert resp.status_code == 422, resp.text

    # Unconditional framework outcomes are mandatory even when they are not redlines.
    request = _gov_cmd_for_product(
        setup, project.product_id, project.project_id, "work.stage.condition.resolve",
        gov["revision"], _reads_of(gov), project_rev=gov["project_revision"],
        condition_key=normal_key, action="waive", reason="申请豁免当前阶段遗留项",
    )
    assert post(setup, request, True).status_code == 422

    # Verify s0_1004 DB constraint trigger is installed on project_governance_events
    with Session(admin) as s:
        trigger_exists = s.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM pg_trigger "
                "WHERE tgname = 'named_condition_resolution' "
                "AND tgrelid = 'project_governance_events'::regclass)"
            )
        )
    assert trigger_exists is True


@pytest.mark.parametrize("cancel", [False, True])
def test_follow_up_tracks_current_assignee_and_cancellation(work, cancel):
    """Fixing follow_ups.py:85: reassigning a stage follow-up task and completing it under the
    new assignee satisfies the follow_up:<task_id> gate check."""
    setup = work.setup
    other = add_category_human(setup, name="Synthetic reassigned assignee")
    # Add the new member to the project team so they can be assigned the task
    team_url = (
        f"/v1/categories/{setup.category}/products/{setup.product}"
        f"/projects/{work.project_id}/team"
    )
    team_before = setup.client.get(team_url, headers=setup.headers).json()
    add_team = setup.client.post(
        team_url,
        headers=setup.headers,
        json={
            "expected_revision": team_before["revision"],
            "request_key": str(uuid4()),
            "changes": [
                {
                    "action": "add",
                    "principal_id": str(other),
                    "roles": [{"key": "mechanical"}],
                }
            ],
        },
    )
    assert add_team.status_code == 200, add_team.text

    # Create and assign a follow-up task to setup.peer
    _, created = execute(
        work,
        CREATE,
        task_payload(
            work,
            title="Synthetic follow-up marking check",
            goal="Verify follow-up task can be reassigned",
            outcomes=[{"key": "marking", "text": "Marking present", "required": True}],
            plan_task=None,
        ),
    )
    work.task_id = UUID(created["result"]["task_id"])
    execute(
        work,
        ASSIGN,
        task_payload(
            work,
            task=find_task(work, "proposed"),
            assignee_id=str(setup.peer),
            recipient_id=str(setup.human),
        ),
    )

    gov = get_governance(setup, work.project_id)
    accepted(
        setup,
        _gov_cmd(
            setup,
            work.project_id,
            "work.stage.adopt",
            gov["revision"],
            _reads_of(gov),
            template="standard@1",
        ),
    )
    gov = get_governance(setup, work.project_id)
    rev, _ = accepted(
        setup,
        _gov_cmd(
            setup,
            work.project_id,
            "work.stage.review.submit",
            gov["revision"],
            _reads_of(gov),
            stage_id=gov["current_stage"]["id"],
        ),
    )
    assigned_ref = find_task(work, "assigned")
    gov = get_governance(setup, work.project_id)
    accepted(
        setup,
        _gov_cmd(
            setup,
            work.project_id,
            "work.stage.decide",
            gov["revision"],
            _reads_of(gov),
            review={"id": rev["subject_id"], "revision": rev["subject_revision"]},
            outcome="approved",
            follow_ups=[
                {
                    "task": assigned_ref,
                    "owner_id": str(setup.peer),
                    "due_date": "2030-12-01",
                }
            ],
        ),
    )
    before = get_governance(setup, work.project_id)
    check = next(c for c in before["gate"]["checks"] if c["key"].startswith("follow_up:"))
    assert check["state"] == "UNKNOWN"

    resolve = _gov_cmd(
        setup,
        work.project_id,
        "work.stage.condition.resolve",
        before["revision"],
        _reads_of(before),
        condition_key=check["key"],
        action="close",
        reason="核对当前跟进任务的终态",
    )
    assert post(setup, resolve, True).status_code == 422
    if cancel:
        execute(
            work,
            "work.task.revise",
            task_payload(
                work, task=find_task(work, "assigned"), action="cancel", reason="已取消工装检查"
            ),
        )
        saved = post(setup, resolve)
        assert saved.status_code == 200, saved.text
        after = get_governance(setup, work.project_id)
        closed = next(c for c in after["gate"]["checks"] if c["key"] == check["key"])
        assert closed["ref"]["resolution"]["receipt_id"] == saved.json()["id"]
        return

    # Reassign the follow-up task from setup.peer to other!
    execute(
        work,
        ASSIGN,
        task_payload(
            work,
            task=find_task(work, "assigned"),
            assignee_id=str(other),
            recipient_id=str(setup.human),
            reason="原执行人调岗，改派给新成员跟进",
        ),
    )
    execute(work, ACCEPT, task_payload(work, task=find_task(work, "assigned")), actor=other)
    execute(
        work,
        START,
        task_payload(work, task=find_task(work, "accepted"), **clock_fields()),
        actor=other,
    )
    execute(
        work,
        SUBMIT,
        task_payload(
            work,
            task=find_task(work, "in_progress"),
            **clock_fields(),
            results=[
                {
                    "key": "marking",
                    "text": "Marking present",
                    "status": "present",
                    "sources": [work.source],
                }
            ],
        ),
        actor=other,
    )
    _, reviewed = execute(
        work,
        REVIEW,
        task_payload(
            work,
            task=find_task(work, "submitted"),
            **clock_fields(),
            decision="accepted",
            checks=[
                {"key": "marking", "decision": "accepted", "reason": "Reassigned work verified"}
            ],
        ),
    )
    after = get_governance(setup, work.project_id)
    check = next(c for c in after["gate"]["checks"] if c["key"].startswith("follow_up:"))
    assert check["state"] == "READY"
    assert check["ref"]["completion_receipt_id"] == reviewed["id"]


def test_b22_portable_inflator_stage_rules_avoid_premature_engineering_release():
    """B-22: tooling, tool_trial, and certification skip formal engineering release packages."""
    fw = Framework.model_validate(starter("new_product", "portable_inflator"))
    facts = {**dict.fromkeys(fw.known_attribute_keys, False), "needs_new_mold": True}
    path = path_for(facts, extra_path_fields=fw.extra_path_fields)
    stages, outcomes, metrics = applicable(fw, facts, path)
    checked = {
        "path": path,
        "framework": {"id": str(uuid4()), "revision": 1},
        "stages": [stage.model_dump(mode="json") for stage in stages],
        "outcomes": [outcome.model_dump(mode="json") for outcome in outcomes],
        "metrics": [metric.model_dump(mode="json") for metric in metrics],
    }
    plan = NS(id=uuid4(), proposal_id=uuid4())
    proposal = NS(
        base_plan_id=None,
        input_snapshot={
            "npi": {
                "checked": checked,
                "basis": {"milestones": {stage.key: f"gate-{stage.key}" for stage in stages}},
            }
        },
    )
    rows = {PlanRevision: plan, PlanProposal: proposal}
    session = NS(get=lambda model, _identity: rows[model])
    template = _framework_template(session, NS(current_plan_id=plan.id))
    by_key = {stage["key"]: stage for stage in template["stages"]}

    for stage_key in ("tooling", "tool_trial", "certification"):
        assert "engineering" not in by_key[stage_key]["rules"], stage_key
        assert by_key[stage_key]["rules"] == ["baseline"], stage_key
        assert by_key[stage_key]["entry_rules"] == ["baseline"], stage_key
    assert by_key["pvt"]["rules"] == ["engineering", "manufacturing", "delivery"]
    assert by_key["mp"]["rules"] == ["engineering", "manufacturing", "delivery"]


def test_h3_preset_certification_and_rf_freeze_points_move_to_dvt():
    """H3 (P277 item 7): cert_sample_freeze (smart_appliance, regulated_safety) and
    rf_ota_freeze (iot_connected) sit at DVT; portable_inflator stays at tool_trial."""
    for preset_key in ("smart_appliance", "regulated_safety"):
        doc = starter("new_product", preset_key)
        fps = {fp["key"]: fp["stage"] for fp in doc["freeze_points"]}
        assert fps["cert_sample_freeze"] == "dvt", preset_key
    iot_doc = starter("new_product", "iot_connected")
    iot_fps = {fp["key"]: fp["stage"] for fp in iot_doc["freeze_points"]}
    assert iot_fps["rf_ota_freeze"] == "dvt"
    inflator_doc = starter("new_product", "portable_inflator")
    inflator_fps = {fp["key"]: fp["stage"] for fp in inflator_doc["freeze_points"]}
    assert inflator_fps["cert_sample_freeze"] == "tool_trial"

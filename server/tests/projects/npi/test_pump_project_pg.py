from copy import deepcopy
from uuid import UUID, uuid4

import pytest
from g0_fixture import create_g0_project
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.session.models import TenantAdministrator
from pdos_next.core.dispatch.outbox import Envelope
from pdos_next.core.models import Outbox
from pdos_next.domain.projects.models import Project
from pdos_next.domain.projects.npi.continuation import queue
from pdos_next.domain.projects.work.models import WorkTaskVersion
from pdos_next.errors import DomainError
from tests.projects.npi.test_framework import FRAMEWORK
from tests.projects.test_project_first_plan import accepted, cmd, post


def framework_command(setup, operation, payload):
    command = cmd(setup, operation, payload)
    command["product_id"] = None
    return command


def test_g0_pins_published_framework_and_t1_rejects_redline_gap(setup, engines, monkeypatch):
    admin, _, _ = engines
    with Session(admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human, active=True))
    initial_framework = deepcopy(FRAMEWORK)
    initial_framework["outcomes"][1]["when_any"] = ["has_firmware_or_app"]
    draft, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.draft",
            {
                "project_type": "new_product",
                "expected_framework_revision": 0,
                "framework": initial_framework,
                "reason": "隔离合成汽车充气泵框架草稿",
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
                "reason": "隔离验证具名发布",
            },
        ),
    )
    skill = SkillCatalog().configuration("work_management")
    accepted(
        setup,
        framework_command(
            setup,
            "ai.skill.enable",
            {
                "skill_key": "work_management",
                "expected_revision": 0,
                "enabled": True,
                "skill_version": skill.version,
                "skill_digest": skill.digest,
            },
        ),
    )
    project = create_g0_project(setup)
    with Session(admin) as s:
        assert (
            str(s.get(Project, UUID(str(project.project_id))).framework_id)
            == published["subject_id"]
        )
        event = s.scalar(
            select(Outbox).where(
                Outbox.tenant_id == setup.tenant,
                Outbox.type == "project.created",
                Outbox.subject_id == UUID(str(project.project_id)),
            )
        )
    envelope = Envelope(
        event_id=str(event.id),
        tenant_id=str(event.tenant_id),
        category_id=str(event.category_id),
        product_id=None,
        subject_id=str(event.subject_id),
        subject_revision=event.subject_revision,
        event_type=event.type,
        schema_version=event.schema_version,
        correlation_id=str(event.correlation_id),
        lease_id=str(uuid4()),
        actor_id=str(event.actor_id),
        requester_id=str(setup.peer),
    )
    _, app, _ = engines
    run = queue(app, envelope)
    assert run is not None
    assert queue(app, envelope) == run
    root = f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project.project_id}"
    response = setup.client.get(root + "/npi", headers=setup.headers)
    assert response.status_code == 200, response.text
    npi = response.json()
    assert npi["path"] == "full"
    assert npi["generation"]["run_id"] == run["subject_id"]
    assert npi["framework"]["id"] == published["subject_id"]

    tasks, basis, milestones = [], {}, {}
    for stage in npi["stages"]:
        outcomes = [o for o in npi["outcomes"] if o["stage"] == stage["key"]]
        if not outcomes:
            continue
        key = "task_" + stage["key"]
        tasks.append({"key": key, "title": outcomes[0]["name"], "discipline": "npi"})
        basis[key] = {
            "role": outcomes[0]["role"],
            "deliverable": outcomes[0]["name"],
            "outcome_keys": [o["key"] for o in outcomes],
            "sources": [
                {
                    "kind": "framework_outcome",
                    "id": published["subject_id"],
                    "revision": 2,
                    "key": o["key"],
                }
                for o in outcomes
            ],
        }
        milestones[stage["key"]] = key
    tasks[0]["depends_on"] = ["review_controls"]
    tasks.append({"key": "review_controls", "title": "核对泵控制逻辑", "discipline": "engineering"})
    basis["review_controls"] = {
        "role": "software",
        "deliverable": "控制逻辑核对记录",
        "outcome_keys": [],
        "sources": [
            next(item["ref"] for item in npi["sources"] if item["ref"]["kind"] == "definition")
        ],
    }
    payload = {
        "project_id": str(project.project_id),
        "expected_project_revision": 1,
        "draft": {
            "project_id": str(project.project_id),
            "expected_project_revision": 1,
            "reason": "隔离合成汽车充气泵计划",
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
    }
    invalid = deepcopy(payload)
    invalid["draft"]["npi"]["tasks"]["task_pvt"]["outcome_keys"] = []
    rejected = post(setup, cmd(setup, "work.plan.apply", invalid), True)
    assert rejected.status_code == 422, rejected.text
    assert any(i["code"] == "REDLINE_UNCOVERED" for i in rejected.json()["detail"]["issues"])

    bootstrap = app._pdos_category_candidate_owner
    scope = bootstrap.store.scope(
        tenant_id=setup.tenant,
        requester_id=setup.human,
        writer_id=setup.agent,
        category_id=setup.category,
        run_id=UUID(run["subject_id"]),
    )
    spec = bootstrap.registry.get("work.plan.apply")
    for intent in ("synthetic-bad-plan-1", "synthetic-bad-plan-1", "synthetic-bad-plan-2"):
        with pytest.raises(DomainError, match="框架检查"):
            bootstrap.prepare_candidate(scope, spec, invalid, intent)
    with pytest.raises(DomainError, match="两次框架检查未通过"):
        bootstrap.prepare_candidate(scope, spec, payload, "synthetic-third-plan")
    stopped = setup.client.get(root + "/npi", headers=setup.headers).json()["generation"]
    assert len(stopped["failures"]) == 2 and stopped["candidate"] is None
    cancelled = setup.client.post(
        f"/v1/categories/{setup.category}/agent-runs/{run['subject_id']}/cancel",
        headers=setup.headers,
    )
    assert cancelled.status_code == 200, cancelled.text
    retry = {"expected_project_revision": 1, "previous_run_id": run["subject_id"]}
    resumed = setup.client.post(root + "/npi/retry", headers=setup.headers, json=retry)
    assert resumed.status_code == 200, resumed.text
    assert resumed.json()["run_id"] != run["subject_id"]
    replay = setup.client.post(root + "/npi/retry", headers=setup.headers, json=retry)
    assert replay.json()["run_id"] == resumed.json()["run_id"]

    team_before = setup.client.get(root + "/team", headers=setup.headers).json()
    assigned_quality = setup.client.post(
        root + "/team",
        headers=setup.headers,
        json={
            "expected_revision": team_before["revision"],
            "request_key": str(uuid4()),
            "changes": [
                {
                    "action": "set_roles",
                    "principal_id": str(setup.peer),
                    "roles": [{"key": "quality"}],
                }
            ],
        },
    )
    assert assigned_quality.status_code == 200, assigned_quality.text
    retry_scope = bootstrap.store.scope(
        tenant_id=setup.tenant,
        requester_id=setup.human,
        writer_id=setup.agent,
        category_id=setup.category,
        run_id=UUID(resumed.json()["run_id"]),
    )
    adapters = bootstrap.adapters()
    reference = adapters.read_tools["work.reference.checklist.read"](
        retry_scope,
        {"project_type": "new_product", "page_size": 2},
    )
    assert reference["total_check_items"] == 687 and len(reference["items"]) == 2
    assert (
        adapters.read_restores["work.reference.checklist.read"](
            retry_scope,
            {"project_type": "new_product", "page_size": 2},
            reference,
        )
        == reference
    )
    with pytest.raises(DomainError, match="已取消"):
        adapters.read_tools["work.reference.checklist.read"](scope, {})
    candidate = bootstrap.prepare_candidate(retry_scope, spec, payload, "recovered-valid-plan")
    command = candidate["command"]
    assert command["payload"]["draft"]["activate_work"] is True
    assert "execution_recipient_id" not in command["payload"]["draft"]
    command["payload"]["draft"]["execution_recipient_id"] = str(setup.human)
    from pdos_next.domain.projects.npi import execution

    real_execute = execution.execute
    counter = 0

    def interrupted_activation(*args, **kwargs):
        nonlocal counter
        counter += 1
        if counter == 2:
            raise DomainError(
                "INTEGRATION_REQUIRED", "Synthetic execution activation interruption", 503
            )
        return real_execute(*args, **kwargs)

    preview = post(setup, command, True)
    assert preview.status_code == 200, preview.text
    assert preview.json()["review"]["execution_recipient"]["id"] == str(setup.human)
    with monkeypatch.context() as patch:
        patch.setattr(execution, "execute", interrupted_activation)
        failed = post(setup, preview.json()["command"])
        assert failed.status_code == 503, failed.text
    with Session(admin) as session:
        assert session.get(Project, UUID(project.project_id)).current_plan_id is None
        assert (
            session.scalar(
                select(WorkTaskVersion.id)
                .where(WorkTaskVersion.project_id == UUID(project.project_id))
                .limit(1)
            )
            is None
        )
    result, verified = accepted(setup, command)
    assert post(setup, verified).json()["id"] == result["id"]
    assert len(result["result"]["task_ids"]) == len(tasks)
    overview = setup.client.get(root, headers=setup.headers).json()["items"][0]
    assert overview["plan"]["forecast"]["calendar_basis"]["basis"] == "weekdays_estimate"
    assert overview["tasks"][0]["forecast"]["role"]

    team = setup.client.get(root + "/team", headers=setup.headers).json()
    updated_team = setup.client.post(
        root + "/team",
        headers=setup.headers,
        json={
            "expected_revision": team["revision"],
            "request_key": str(uuid4()),
            "changes": [
                {
                    "action": "set_roles",
                    "principal_id": str(setup.peer),
                    "roles": [{"key": "test_engineering"}],
                }
            ],
        },
    )
    assert updated_team.status_code == 200, updated_team.text
    evt = next(task for task in overview["tasks"] if task["forecast"]["key"] == "task_evt")
    source = {
        "project_id": str(project.project_id),
        "sources": [],
        "reason": "合成泵任务验证",
        "plan_task": {"id": evt["id"], "revision": 1},
        "title": evt["forecast"]["title"],
        "goal": evt["forecast"]["deliverable"],
        "outcomes": [{"key": "performance_report", "text": "泵性能报告", "required": True}],
    }
    work_route = f"/v1/categories/{setup.category}/products/{setup.product}/project-work"
    work_read = work_route + f"?project_id={project.project_id}"
    initial_work = setup.client.get(work_read, headers=setup.headers).json()
    assert len(initial_work["tasks"]) == len(tasks)
    assert {
        item["checked_plan_source"]["key"]
        for item in initial_work["tasks"]
        if item["state"] == "assigned"
    } == {"task_pvt", "task_mp"}
    assert initial_work["commitments"] == []
    generated = next(
        item for item in initial_work["tasks"] if item["plan_task"] == source["plan_task"]
    )
    assert generated["state"] == "proposed"
    second_intent = cmd(setup, "work.task.create", source)
    assert post(setup, second_intent).status_code == 409
    task_ref = {"id": generated["id"], "revision": 1}
    assign_payload = {
        "project_id": str(project.project_id),
        "sources": [],
        "reason": "按测试工程角色分派",
        "task": task_ref,
        "assignee_id": str(setup.peer),
        "recipient_id": str(setup.human),
    }
    off_role = post(
        setup,
        cmd(
            setup,
            "work.task.assign",
            {
                **assign_payload,
                "assignee_id": str(setup.human),
            },
        ),
        True,
    )
    # P245 (W13-21): for a person's assignment the plan role is a suggestion; a current team
    # member outside the role can be chosen. Only the preview ran, so nothing was written.
    assert off_role.status_code == 200, off_role.text
    assignment, _ = accepted(setup, cmd(setup, "work.task.assign", assign_payload))
    assert assignment["operation"] == "work.task.assign"
    work_route = f"/v1/categories/{setup.category}/products/{setup.product}/project-work"
    work_read = work_route + f"?project_id={project.project_id}"
    assert setup.client.get(work_read, headers=setup.headers).json()["commitments"] == []
    accept = cmd(
        setup,
        "work.task.accept",
        {
            "project_id": str(project.project_id),
            "sources": [],
            "reason": "本人承接及确认日期",
            "task": {**task_ref, "revision": 2},
            "promise": {"promised_at": "2026-12-03T12:00:00Z", "original_timezone": "UTC"},
        },
    )
    assert post(setup, accept, True).status_code == 403
    peer_headers = {"Authorization": f"Bearer {setup.tokens[setup.peer]}"}
    command_path = f"/v1/categories/{setup.category}/commands"
    preview = setup.client.post(command_path + "/preview", headers=peer_headers, json=accept)
    assert preview.status_code == 200, preview.text
    recorded = setup.client.post(command_path, headers=peer_headers, json=preview.json()["command"])
    assert recorded.status_code == 200, recorded.text
    work = setup.client.get(work_read, headers=setup.headers).json()
    actual_task = next(item for item in work["tasks"] if item["id"] == generated["id"])
    assert actual_task["state"] == "accepted"
    assert actual_task["checked_plan_source"]["task"] == source["plan_task"]
    assert actual_task["time_basis"]["current_plan_id"] == result["subject_id"]
    assert actual_task["time_basis"]["baseline_id"] is None
    assert actual_task["time_basis"]["forecast_finish"] is None
    peer_work = setup.client.get(work_read, headers=peer_headers)
    assert peer_work.status_code == 200, peer_work.text
    assert (
        next(item for item in peer_work.json()["tasks"] if item["id"] == generated["id"])[
            "time_basis"
        ]
        == actual_task["time_basis"]
    )
    assert work["commitments"][0]["promisor_id"] == str(setup.peer)
    assert work["commitments"][0]["receipt_id"] != recorded.json()["id"]
    fulfillment = setup.client.get(
        work_route + f"/fulfillment?project_id={project.project_id}", headers=peer_headers
    )
    assert fulfillment.status_code == 200, fulfillment.text
    waiting = next(
        item for item in fulfillment.json()["commitments"] if item["task_id"] == generated["id"]
    )
    assert waiting["sources"] == [] and waiting["can_review"] is False
    uncovered = setup.client.post(
        command_path + "/preview",
        headers=peer_headers,
        json=cmd(
            setup,
            "work.task.revise",
            {
                "project_id": str(project.project_id),
                "sources": [],
                "task": {"id": generated["id"], "revision": 3},
                "action": "cancel",
                "reason": "检验禁止移除唯一的当前计划成果任务",
            },
        ),
    )
    assert uncovered.status_code == 422, uncovered.text
    assert uncovered.json()["detail"]["issues"] == [
        {"code": "OUTCOME_UNCOVERED", "key": "performance_report"}
    ]

    live = setup.client.get(work_read, headers=setup.headers).json()["tasks"]
    quality_tasks = [
        item
        for item in live
        if any(
            outcome["key"] in {"eol_test_capability", "first_production_release"}
            for outcome in item["outcomes"]
        )
    ]
    kept, merged = quality_tasks
    merge_payload = {
        "project_id": str(project.project_id),
        "sources": [],
        "task": {"id": kept["id"], "revision": kept["revision"]},
        "action": "merge",
        "merge_from": [{"id": merged["id"], "revision": merged["revision"]}],
        "outcomes": [*kept["outcomes"], *merged["outcomes"]],
        "reason": "同一质量角色合并尚未承接的成果任务，保留两项红线",
    }
    accepted_source = deepcopy(merge_payload)
    accepted_source["merge_from"] = [{"id": generated["id"], "revision": 3}]
    refused = post(setup, cmd(setup, "work.task.revise", accepted_source), True)
    assert refused.status_code == 409 and "已承接" in refused.json()["message"]
    missing_result = deepcopy(merge_payload)
    missing_result["outcomes"] = kept["outcomes"]
    assert post(setup, cmd(setup, "work.task.revise", missing_result), True).status_code == 422
    merged_receipt, _ = accepted(setup, cmd(setup, "work.task.revise", merge_payload))
    merged_work = setup.client.get(work_read, headers=setup.headers).json()["tasks"]
    kept_now = next(item for item in merged_work if item["id"] == kept["id"])
    source_now = next(item for item in merged_work if item["id"] == merged["id"])
    assert kept_now["merged_from"] == merge_payload["merge_from"]
    assert source_now["state"] == "cancelled"
    assert source_now["cancellation"]["superseded_by"] == {
        "id": kept["id"],
        "revision": kept_now["revision"],
    }
    assert source_now["history"][-1]["receipt_id"] != merged_receipt["id"]

    automatic_stages = setup.client.get(root + "/governance", headers=setup.headers).json()
    assert automatic_stages["revision"] == 1
    assert automatic_stages["current_stage"]["key"] == "planning"
    assert automatic_stages["history"][0]["operation"] == "work.stage.adopt"
    baseline = post(
        setup,
        cmd(
            setup,
            "work.baseline.approve",
            {
                "project_id": str(project.project_id),
                "expected_project_revision": 2,
                "expected_governance_revision": 1,
                "reason": "验证规格冻结顺序",
                "plan": {"id": result["subject_id"], "revision": 1},
            },
        ),
        True,
    )
    assert baseline.status_code == 409, baseline.text
    assert "规格冻结" in baseline.json()["message"]

    catalog = setup.client.get("/v1/role-catalog", headers=setup.headers).json()
    deletion = setup.client.post(
        "/v1/role-catalog",
        headers=setup.headers,
        json={
            "expected_revision": catalog["revision"],
            "request_key": str(uuid4()),
            "roles": [role for role in catalog["roles"] if role["key"] != "software"],
        },
    )
    assert deletion.status_code == 409, deletion.text
    assert deletion.json()["detail"]["role_keys"] == ["software"]

    governance = setup.client.get(root + "/governance", headers=setup.headers)
    assert governance.status_code == 200, governance.text
    stage_id = governance.json()["current_stage"]["id"]
    new_framework = deepcopy(initial_framework)
    new_framework["outcomes"].append(
        {
            "key": "serial_trace",
            "stage": "pvt",
            "name": "试产追溯批号",
            "role": "quality",
            "redline": True,
        }
    )
    draft, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.draft",
            {
                "project_type": "new_product",
                "framework": new_framework,
                "expected_framework_revision": 2,
                "reason": "新增试产追溯红线",
            },
        ),
    )
    published2, _ = accepted(
        setup,
        framework_command(
            setup,
            "work.framework.publish",
            {
                "project_type": "new_product",
                "framework_id": draft["subject_id"],
                "expected_framework_revision": 3,
                "action": "publish",
                "reason": "隔离合成新版发布",
            },
        ),
    )
    fixed = setup.client.get(root + "/npi", headers=setup.headers).json()
    assert fixed["framework"]["id"] == published["subject_id"]
    assert fixed["new_framework"]["id"] == published2["subject_id"]
    assert fixed["differences"][0]["key"] == "serial_trace"
    with pytest.raises(IntegrityError, match="Framework upgrade requires"):
        with Session(admin) as s, s.begin():
            s.execute(
                text("UPDATE projects SET framework_id=:framework WHERE id=:project"),
                {
                    "framework": published2["subject_id"],
                    "project": str(project.project_id),
                },
            )

    change = deepcopy(payload["draft"])
    change.update(expected_project_revision=2, base_plan_id=result["subject_id"])
    change["npi"].update(framework_id=published2["subject_id"], framework_revision=4)
    for task in change["npi"]["tasks"].values():
        for source in task["sources"]:
            if source["kind"] == "framework_outcome":
                source.update(id=published2["subject_id"], revision=4)
    assert post(setup, cmd(setup, "work.plan.propose", change)).status_code == 422
    pvt = change["npi"]["tasks"]["task_pvt"]
    pvt["outcome_keys"].append("serial_trace")
    pvt["sources"].append(
        {
            "kind": "framework_outcome",
            "id": published2["subject_id"],
            "revision": 4,
            "key": "serial_trace",
        }
    )
    candidate = post(setup, cmd(setup, "work.plan.propose", change))
    assert candidate.status_code == 200, candidate.text
    assert (
        setup.client.get(root + "/npi", headers=setup.headers).json()["framework"]
        == fixed["framework"]
    )
    upgrade, verified_upgrade = accepted(
        setup,
        cmd(
            setup,
            "work.plan.apply",
            {
                "project_id": str(project.project_id),
                "expected_project_revision": 2,
                "proposal_id": candidate.json()["subject_id"],
            },
        ),
    )
    assert post(setup, verified_upgrade).json()["id"] == upgrade["id"]
    assert upgrade["result"]["framework_upgrade"]["to"]["id"] == published2["subject_id"]
    updated = setup.client.get(root + "/npi", headers=setup.headers).json()
    assert updated["framework"]["id"] == published2["subject_id"]
    stages = setup.client.get(root + "/governance", headers=setup.headers).json()
    assert stages["current_stage"]["id"] == stage_id
    assert stages["baseline"] is None
    assert stages["gate"]["framework_review"]["redlines"][0]["key"] == "serial_trace"
    waiver_basis = stages["waiver_basis"]
    assert waiver_basis["outcomes"][0]["key"] == "performance_report"
    waiver_payload = {
        "project_id": str(project.project_id),
        "expected_project_revision": 3,
        "expected_governance_revision": stages["revision"],
        "framework": waiver_basis["framework"],
        "definition": waiver_basis["definition"],
        "outcome_key": "eol_test_capability",
        "reason": "试图去掉永久红线应被拒绝",
    }
    assert post(setup, cmd(setup, "work.outcome.waive", waiver_payload), True).status_code == 422
    waiver_payload.update(outcome_key="performance_report", reason="合成条件成果的具名豁免验证")
    changed_definition = deepcopy(waiver_payload)
    changed_definition["definition"]["revision"] += 1
    assert (
        post(setup, cmd(setup, "work.outcome.waive", changed_definition), True).status_code == 409
    )
    waived, replay = accepted(setup, cmd(setup, "work.outcome.waive", waiver_payload))
    assert post(setup, replay).json()["id"] == waived["id"]
    status = setup.client.get(root + "/governance", headers=setup.headers).json()
    assert status["waiver_basis"]["current"]["performance_report"]["receipt_id"] == waived["id"]
    optional = deepcopy(change)
    optional.update(expected_project_revision=3, base_plan_id=upgrade["subject_id"])
    optional["npi"]["tasks"]["task_evt"]["outcome_keys"] = []
    proposed = post(setup, cmd(setup, "work.plan.propose", optional))
    assert proposed.status_code == 200, proposed.text
    assert (
        next(
            item
            for item in setup.client.get(work_read, headers=peer_headers).json()["tasks"]
            if item["id"] == generated["id"]
        )["state"]
        == "accepted"
    )
    member_plan = setup.client.get(root, headers=peer_headers)
    assert member_plan.status_code == 200, member_plan.text
    assert member_plan.json()["items"][0]["plan"]["id"] == upgrade["subject_id"]
    assert proposed.json()["subject_id"] not in {
        candidate["id"] for candidate in member_plan.json()["items"][0]["proposals"]
    }


def test_pinned_project_retains_roles_before_its_first_plan(setup, engines):
    with Session(engines[0]) as session, session.begin():
        session.add(
            TenantAdministrator(
                tenant_id=setup.tenant,
                principal_id=setup.human,
                active=True,
            )
        )

    def publish(document, base_revision):
        draft, _ = accepted(
            setup,
            framework_command(
                setup,
                "work.framework.draft",
                {
                    "project_type": "new_product",
                    "expected_framework_revision": base_revision,
                    "framework": document,
                    "reason": "合成框架历史角色验证",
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
                    "expected_framework_revision": base_revision + 1,
                    "framework_id": draft["subject_id"],
                    "action": "publish",
                    "reason": "合成框架历史角色验证发布",
                },
            ),
        )
        return published

    original = deepcopy(FRAMEWORK)
    original["outcomes"].append(
        {
            "key": "appearance",
            "name": "泵外观核对",
            "stage": "evt",
            "role": "industrial_design",
        }
    )
    first = publish(original, 0)
    project = create_g0_project(setup)
    second = publish(FRAMEWORK, 2)
    assert first["subject_id"] != second["subject_id"]
    root = f"/v1/categories/{setup.category}/products/{setup.product}/projects/{project.project_id}"
    fixed = setup.client.get(root + "/npi", headers=setup.headers).json()
    assert fixed["framework"]["id"] == first["subject_id"]
    assert fixed["new_framework"]["id"] == second["subject_id"]
    roles = setup.client.get("/v1/role-catalog", headers=setup.headers).json()
    removed = setup.client.post(
        "/v1/role-catalog",
        headers=setup.headers,
        json={
            "expected_revision": roles["revision"],
            "request_key": str(uuid4()),
            "roles": [role for role in roles["roles"] if role["key"] != "industrial_design"],
        },
    )
    assert removed.status_code == 409, removed.text
    assert removed.json()["detail"]["role_keys"] == ["industrial_design"]

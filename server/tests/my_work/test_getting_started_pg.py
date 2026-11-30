"""Role cold-start guide (D90, P230) on the marked synthetic PostgreSQL fixture; no model calls."""

import time
from datetime import timedelta
from hashlib import sha256
from types import SimpleNamespace
from uuid import UUID, uuid4

from g0_fixture import (
    _product_manager,
    add_category_human,
    create_g0_project,
    read_proposal,
    run_command,
)
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import (
    AgentRun,
    TenantAdministrator,
    TenantPilotAdmission,
    ValidationBudget,
)
from pdos_next.core.clock import now
from pdos_next.core.contracts import Command
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Grant, Principal, Receipt, WorkspaceInvite
from pdos_next.core.service import Context, execute
from pdos_next.domain.my_work.onboarding_models import PersonalOnboarding

ROOT = "/v1/personal/getting-started"


def get(setup, actor=None):
    response = setup.client.get(ROOT, headers={
        "Authorization": f"Bearer {setup.tokens[actor or setup.human]}"})
    assert response.status_code == 200, response.text
    return response.json()


def post(setup, body, actor=None):
    return setup.client.post(ROOT, json=body, headers={
        "Authorization": f"Bearer {setup.tokens[actor or setup.human]}"})


def steps(view):
    return {step["key"]: step for track in view["tracks"] for step in track["steps"]}


def enable_pai(setup, *people, keep_admin=False):
    """Enable tenant default model via real T1 command and grant active personal budgets."""
    from fastapi.testclient import TestClient

    from pdos_next.agent.domain_bindings.bootstrap import RuntimePorts
    from pdos_next.api import create_app
    from pdos_next.schemas.model_configuration import ModelMetadata
    from tests.agent.kernel.test_model_configuration_transactions import (
        SyntheticSecrets,
        submit,
    )

    with Session(setup.admin) as session, session.begin():
        admin = session.scalar(select(TenantAdministrator).where(
            TenantAdministrator.tenant_id == setup.tenant,
            TenantAdministrator.principal_id == setup.human,
        ))
        if admin is None:
            session.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human))
        else:
            admin.active = True
    client = TestClient(create_app(
        setup.engine, setup.auth,
        agent_runtime_ports=RuntimePorts(secrets=SyntheticSecrets(setup.tenant)),
    ))
    try:
        saved, _ = submit(setup, client, {
            "command_id": str(uuid4()), "idempotency_key": str(uuid4()),
            "operation": "model.configuration.save", "category_id": str(setup.category),
            "expected_revision": 1, "product_id": None, "source_read_set": [],
            "payload": {
                "expected_revision": 0, "enabled": True,
                "metadata": ModelMetadata(
                    protocol="openai-compatible", base_url="https://model.example.invalid/v1",
                    model="synthetic-model", model_version="2026-10",
                    context_window_tokens=128000, timeout_seconds=30,
                ).model_dump(mode="json"),
            },
        })
        assert saved.status_code == 200, saved.text
    finally:
        client.close()
    with Session(setup.admin) as session, session.begin():
        if not keep_admin:
            admin = session.scalar(select(TenantAdministrator).where(
                TenantAdministrator.tenant_id == setup.tenant,
                TenantAdministrator.principal_id == setup.human,
            ))
            if admin is not None:
                admin.active = False
        for person in people or (setup.human,):
            session.add(ValidationBudget(
                tenant_id=setup.tenant, requester_id=person, active=True,
                limit_micro_usd=5_000_000, input_token_limit=2_000_000,
                output_token_limit=500_000, call_limit=500,
            ))


def parameter():
    return {"parameter_id": None, "expected_current_version": 0, "key": "noise", "name": "噪声",
            "value_type": "number", "unit": "dB", "direction": "lower",
            "standard_condition": None, "method": None, "acceptance_criterion": None,
            "change_note": "合成规格字典"}


def proposal(setup):
    created, _ = run_command(setup, "proposal.create", {
        "title": "合成起步提案", "entry_kind": "new_product", "brief": "验证起步指引",
        "groups": {"items": [
            {"kind": "section", "content": {"key": "worth_it", "text": "验证起步指引"}},
            {"kind": "option", "content": {"name": "Develop", "kind": "new"}},
            {"kind": "option", "content": {"name": "Keep current state", "kind": "do_nothing"}},
        ]},
    })
    return created["subject_id"]


def test_member_and_pai_disabled_fallback(setup):
    """OB-2 & OB-3: without model config, pai_status explains why and 问小Pai stays hidden."""
    view = get(setup)
    assert view["revision"] == 0 and view["welcome"]["seen"] is False
    assert view["welcome"]["pai_status"]["ready"] is False
    assert view["welcome"]["pai_status"]["state"] == "model_disabled"
    assert view["welcome"]["access"] == [{
        "category_id": str(setup.category), "name": "汽车充气泵", "level": "edit",
        "level_label": "可编辑", "owner": True,
    }]
    assert [t["key"] for t in view["tracks"]] == ["member"]
    assert view["show_card"] is True
    by_key = steps(view)
    # Member track omits first_pai_question while Xiaopai is unavailable (design §3.4).
    assert {k: s["state"] for k, s in by_key.items()} == {
        "accept_first_task": "waiting",
        "first_progress_update": "waiting",
    }
    assert "汽车充气泵" in by_key["accept_first_task"]["reason"]
    assert by_key["accept_first_task"]["action"] is None

    enable_pai(setup, setup.human, setup.peer)
    ready_view = get(setup)
    assert ready_view["welcome"]["pai_status"]["ready"] is True
    assert steps(ready_view)["first_pai_question"]["pai"]["kind"] == "personal"
    peer = get(setup, setup.peer)
    assert peer["welcome"]["access"][0]["owner"] is False
    assert [t["key"] for t in peer["tracks"]] == ["member"]


def test_product_track_follows_facts_and_reviewer_rule(setup):
    _product_manager(setup, setup.human)
    # Without Xiaopai enabled, product steps keep action links but hide pai prompts (OB-2).
    unconfigured = steps(get(setup))
    assert unconfigured["category_materials"]["pai"] is None
    assert unconfigured["category_materials"]["action"] is not None

    enable_pai(setup, setup.human)
    view = get(setup)
    assert view["show_card"] is True
    assert [t["key"] for t in view["tracks"]] == ["product"]
    first = steps(view)
    assert {k: s["state"] for k, s in first.items()} == {
        "category_materials": "ready", "first_proposal": "ready", "first_g0_submit": "waiting",
    }
    assert first["first_g0_submit"]["reason"] == "先起草一份立项提案。"
    assert first["first_g0_submit"]["action"] is None
    assert first["category_materials"]["pai"]["category_id"] == str(setup.category)
    assert len(first["category_materials"]["how"]) >= 2
    assert all("T0" not in line and "T1" not in line and "T2" not in line
               for s in first.values() for line in s["how"])
    category_href = f"?area=category&category={setup.category}"
    assert first["category_materials"]["action"]["href"] == category_href

    # A boundary note is not a competitor, voice or parameter: still not done.
    run_command(setup, "category.knowledge.add",
                {"kind": "boundary", "content": {"definition": "按主要用途划分"}})
    assert steps(get(setup))["category_materials"]["state"] == "ready"
    run_command(setup, "category.parameter.publish", parameter())
    materials = steps(get(setup))["category_materials"]
    assert materials["state"] == "done" and materials["pai"] is None and materials["how"] == []

    proposal_id = proposal(setup)
    after = steps(get(setup))
    assert after["first_proposal"]["state"] == "done"
    assert after["first_g0_submit"]["state"] == "ready"
    assert after["first_g0_submit"]["action"]["href"] == (
        f"/categories/{setup.category}/proposals/{proposal_id}")

    with Session(setup.admin) as session, session.begin():
        session.get(TenantPilotAdmission, setup.tenant).active = False
    blocked = steps(get(setup))["first_g0_submit"]
    assert blocked["state"] == "waiting" and "另一位有产品管理权限" in blocked["reason"]
    assert "你是品类负责人" in blocked["reason"] and blocked["action"] is not None

    reviewer = add_category_human(setup, name="合成评审人")
    _product_manager(setup, reviewer)
    assert steps(get(setup))["first_g0_submit"]["state"] == "ready"
    row = read_proposal(setup, proposal_id)
    run_command(setup, "proposal.g0.submit", {
        "proposal_id": proposal_id, "expected_revision": row["revision"],
        "reviewer_id": str(reviewer),
        "missing_inputs_reason": "合成概念阶段评审，规格与依据在首轮设计评审补齐。",
    }, revision=row["revision"])
    done = get(setup)
    assert all(s["state"] == "done" for s in steps(done).values())
    assert done["tracks"][0]["completed"] is True and done["show_card"] is False

    # Revoked product management removes the product track and leaves the member track (OB-6).
    with Session(setup.admin) as session, session.begin():
        grant = session.scalar(select(Grant).where(
            Grant.tenant_id == setup.tenant, Grant.category_id == setup.category,
            Grant.principal_id == setup.human))
        grant.product_manager = False
    assert [t["key"] for t in get(setup)["tracks"]] == ["member"]


def test_admin_and_management_tracks_follow_workspace_facts(setup):
    """OB-1: admin track (model/budget, framework, invite, reviewer) + management track."""
    # Start as sole active human + tenant administrator.
    with Session(setup.admin) as session, session.begin():
        session.get(Principal, setup.peer).active = False
        session.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human))
    _product_manager(setup, setup.human)

    first = get(setup)
    assert first["welcome"]["administrator"] is True
    assert [t["key"] for t in first["tracks"]] == ["admin", "product"]
    admin_steps = {s["key"]: s for s in first["tracks"][0]["steps"]}
    assert {k: s["state"] for k, s in admin_steps.items()} == {
        "pai_ready": "ready",
        "publish_framework": "ready",
        "invite_colleague": "ready",
        "g0_reviewer": "waiting",
    }

    # Issuing a workspace invite moves invite_colleague to waiting until someone joins.
    with Session(setup.admin) as session, session.begin():
        session.add(WorkspaceInvite(
            tenant_id=setup.tenant, token_hash=sha256(uuid4().bytes).hexdigest(), label="试点邀请",
            role="member_write", category_ids=[str(setup.category)],
            max_uses=5, used_count=0, expires_at=now() + timedelta(hours=24),
            created_by=setup.human,
        ))
    assert steps(get(setup))["invite_colleague"]["state"] == "waiting"

    # Enable Xiaopai (model + personal budget) and reactivate peer + grant PM.
    enable_pai(setup, setup.human, keep_admin=True)
    with Session(setup.admin) as session, session.begin():
        session.get(Principal, setup.peer).active = True
    _product_manager(setup, setup.peer)
    after_admin = {s["key"]: s for s in get(setup)["tracks"][0]["steps"]}
    assert after_admin["pai_ready"]["state"] == "done"
    assert after_admin["invite_colleague"]["state"] == "done"
    assert after_admin["g0_reviewer"]["state"] == "done"

    # Selecting management role surfaces management track; setting cockpit home completes step 1.
    pref = setup.client.post("/v1/personal/preferences", headers=setup.headers, json={
        "expected_revision": 0, "preferences": {"role": "management"},
    })
    assert pref.status_code == 200, pref.text
    mgmt_view = get(setup)
    assert mgmt_view["welcome"]["role"] == "management"
    assert "management" in [t["key"] for t in mgmt_view["tracks"]]
    mgmt_steps = {
        s["key"]: s
        for s in next(t for t in mgmt_view["tracks"] if t["key"] == "management")["steps"]
    }
    assert {k: s["state"] for k, s in mgmt_steps.items()} == {
        "default_cockpit": "ready", "weekly_summary": "ready",
    }
    pref2 = setup.client.post("/v1/personal/preferences", headers=setup.headers, json={
        "expected_revision": 1,
        "preferences": {"role": "management", "default_home": "cockpit"},
    })
    assert pref2.status_code == 200, pref2.text
    assert steps(get(setup))["default_cockpit"]["state"] == "done"


def test_self_state_welcome_dismiss_restore_conflict_and_isolation(setup):
    _product_manager(setup, setup.human)
    receipt_count = select(func.count()).select_from(Receipt).where(
        Receipt.tenant_id == setup.tenant
    )
    with Session(setup.admin) as session:
        receipts = session.scalar(receipt_count)
    seen = post(setup, {"expected_revision": 0, "action": "welcome_seen"})
    assert seen.status_code == 200, seen.text
    assert seen.json()["revision"] == 1 and seen.json()["welcome"]["seen"] is True
    replay = post(setup, {"expected_revision": 0, "action": "welcome_seen"})
    assert replay.status_code == 200 and replay.json()["revision"] == 1
    stale = post(setup, {"expected_revision": 0, "action": "dismiss_track", "track": "product"})
    assert stale.status_code == 409 and stale.json()["code"] == "VERSION_CONFLICT"
    dismissed = post(setup, {"expected_revision": 1, "action": "dismiss_track", "track": "product"})
    assert dismissed.status_code == 200, dismissed.text
    assert dismissed.json()["tracks"][0]["dismissed"] is True
    assert dismissed.json()["show_card"] is False
    hint = post(setup, {"expected_revision": 2, "action": "hint_seen", "hint": "proposal_editor"})
    assert hint.status_code == 200 and hint.json()["seen_hints"] == ["proposal_editor"]
    assert post(setup, {"expected_revision": 2, "action": "hint_seen",
                        "hint": "proposal_editor"}).json()["revision"] == 3
    restored = post(setup, {"expected_revision": 3, "action": "restore"})
    assert restored.json()["show_card"] is True and restored.json()["revision"] == 4
    assert restored.json()["seen_hints"] == []
    for bad in ({"expected_revision": 4, "action": "dismiss_track"},
                {"expected_revision": 4, "action": "hint_seen"},
                {"expected_revision": 4, "action": "hint_seen", "hint": "unknown_hint"},
                {"expected_revision": 4, "action": "welcome_seen", "track": "product"},
                {"expected_revision": 4, "action": "welcome_seen", "hint": "proposal_editor"},
                {"expected_revision": 4, "action": "dismiss_track", "track": "owner"}):
        assert post(setup, bad).status_code == 422
    assert get(setup, setup.peer)["welcome"]["seen"] is False
    assert setup.client.get(ROOT, headers={
        "Authorization": f"Bearer {setup.tokens[setup.other_human]}"}).status_code in {200, 403}
    with Session(setup.admin) as session:
        assert session.scalar(receipt_count) == receipts
        rows = session.scalars(select(PersonalOnboarding).where(
            PersonalOnboarding.tenant_id == setup.tenant)).all()
        assert [(r.owner_id, r.revision) for r in rows] == [(setup.human, 4)]


def test_expired_grant_hides_access(setup):
    with Session(setup.admin) as session, session.begin():
        grant = session.scalar(select(Grant).where(
            Grant.tenant_id == setup.tenant, Grant.principal_id == setup.human))
        grant.expires_at = now() - timedelta(seconds=1)
        grant.product_manager = True
    view = get(setup)
    assert view["welcome"]["access"] == [] and view["tracks"] == []


def test_agent_role_has_no_table_access(setup):
    with Session(setup.admin) as session:
        rows = session.execute(text(
            "SELECT grantee, privilege_type FROM information_schema.role_table_grants "
            "WHERE table_name='personal_onboarding'")).all()
    assert {grantee for grantee, _ in rows} <= {"pdos_next_app", "postgres", "pdos_next_owner"}
    assert not any(grantee == "pdos_agent" for grantee, _ in rows)


def test_my_work_read_shares_exact_steps_and_drops_when_dismissed(setup):
    """OB-8: my_work.read gets the exact same open steps as GET /v1/personal/getting-started."""
    from pdos_next.agent.domain_bindings.personal_work_reads import PersonalWorkReads
    from pdos_next.agent.session.run_store import KernelStore
    from tests.agent.kernel.test_run_continuation import scope, start

    _product_manager(setup, setup.human)
    page = get(setup)
    run_id, _ = start(setup, personal=True)
    bound = scope(setup, run_id, personal=True)
    port = PersonalWorkReads(KernelStore(setup.engine), None)
    first = port.call(bound, {})
    assert [s["key"] for s in first["getting_started"]["steps"]] == [
        s["key"] for t in page["tracks"] for s in t["steps"] if s["state"] != "done"
    ]
    assert [s["state"] for s in first["getting_started"]["steps"]] == [
        s["state"] for t in page["tracks"] for s in t["steps"] if s["state"] != "done"
    ]
    dismissed = post(setup, {"expected_revision": 0, "action": "dismiss_track", "track": "product"})
    assert dismissed.status_code == 200
    after = port.call(bound, {})
    assert "getting_started" not in after


def test_project_owner_and_engineer_tracks_follow_facts_and_independent_dismiss(setup):
    """OB-3, OB-4, OB-5, OB-7, OB-9: project owner + engineer tracks and read latency."""
    from projects.fulfillment_pg import test_workflow as fulfillment
    from projects.work_pg import test_workflow as flow
    from team_fixture import add_member, remove_member

    from pdos_next.domain.projects.work.constants import ACCEPT, ASSIGN, CREATE, START

    _product_manager(setup, setup.human)
    engineer = add_category_human(setup, name="合成结构工程师")
    enable_pai(setup, setup.human, engineer)

    assert post(setup, {"expected_revision": 0, "action": "dismiss_track",
                        "track": "product"}).status_code == 200
    assert get(setup)["show_card"] is False

    before_join = get(setup, engineer)
    assert [t["key"] for t in before_join["tracks"]] == ["member"]
    assert "汽车充气泵" in steps(before_join)["accept_first_task"]["reason"]

    project = create_g0_project(setup, name="A3 便携充气泵")
    remove_member(setup, project.project_id, setup.peer)

    t0 = time.perf_counter()
    owner_view = get(setup)
    elapsed = time.perf_counter() - t0
    assert elapsed < 0.5, f"Cold-start read too slow: {elapsed:.3f}s"
    assert owner_view["show_card"] is True
    assert [t["key"] for t in owner_view["tracks"]] == ["product", "project_owner"]
    owner_track = next(t for t in owner_view["tracks"] if t["key"] == "project_owner")
    assert "A3 便携充气泵" in owner_track["title"]
    owner_steps = {s["key"]: s for s in owner_track["steps"]}
    assert owner_steps["project_plan"]["state"] == "waiting"
    assert owner_steps["project_team"]["state"] == "ready"
    assert owner_steps["first_task_assign"]["state"] == "waiting"
    assert owner_steps["project_cadence"]["state"] == "ready"

    add_member(setup, project.project_id, engineer)
    owner_steps = {
        s["key"]: s
        for s in next(t for t in get(setup)["tracks"] if t["key"] == "project_owner")["steps"]
    }
    assert owner_steps["project_team"]["state"] == "done"
    assert owner_steps["first_task_assign"]["state"] == "ready"
    eng_joined = steps(get(setup, engineer))
    assert eng_joined["accept_first_task"]["state"] == "waiting"
    assert "A3 便携充气泵" in eng_joined["accept_first_task"]["reason"]
    assert "Synthetic owner" in eng_joined["accept_first_task"]["reason"]

    line = "Synthetic project onboarding task source line."
    with tenant_session(
        setup.engine, setup.tenant, actor_id=setup.human, requester_id=setup.human,
        category_id=setup.category,
    ) as session:
        art = execute(
            session,
            Context(setup.tenant, setup.human, setup.human, category_id=setup.category),
            Command(
                command_id=uuid4(), idempotency_key=f"ob-source:{uuid4()}",
                operation="evidence.artifact.register", category_id=setup.category,
                product_id=setup.product, expected_revision=1,
                payload={"title": "合成任务依据", "source_label": "本地合成",
                         "content": line + "\n", "visibility": "category"},
            ),
        )
    source = {
        "kind": "artifact", "id": str(art["subject_id"]), "revision": 1,
        "position": "line:1;quote_sha256:" + sha256(line.encode()).hexdigest(),
    }
    work = SimpleNamespace(setup=setup, project_id=UUID(project.project_id), source=source)
    t1 = flow.execute(
        work,
        CREATE,
        flow.payload(
            work,
            title="结构 3D 设计",
            goal="输出 3D 图纸",
            outcomes=[{"key": "cad", "text": "3D 图纸", "required": True}],
            plan_task=None,
        ),
    )[1]
    t1_assigned = flow.execute(
        work,
        ASSIGN,
        flow.payload(
            work,
            task=fulfillment._task_ref(t1),
            assignee_id=str(engineer),
            recipient_id=str(setup.human),
        ),
    )[1]
    owner_steps = {
        s["key"]: s
        for s in next(t for t in get(setup)["tracks"] if t["key"] == "project_owner")["steps"]
    }
    assert owner_steps["first_task_assign"]["state"] == "done"

    eng_assigned = steps(get(setup, engineer))
    assert eng_assigned["accept_first_task"]["state"] == "ready"
    assert f"project={project.project_id}" in eng_assigned["accept_first_task"]["action"]["href"]
    assert "projectView=tasks" in eng_assigned["accept_first_task"]["action"]["href"]

    t1_accepted = flow.execute(
        work,
        ACCEPT,
        flow.payload(work, task=fulfillment._task_ref(t1_assigned)),
        actor=engineer,
    )[1]
    eng_accepted = steps(get(setup, engineer))
    assert eng_accepted["accept_first_task"]["state"] == "done"
    assert eng_accepted["first_progress_update"]["state"] == "ready"
    assert eng_accepted["first_progress_update"]["pai"]["project_id"] == project.project_id

    flow.execute(
        work,
        START,
        flow.payload(work, task=fulfillment._task_ref(t1_accepted), **flow.clock_fields()),
        actor=engineer,
    )
    assert steps(get(setup, engineer))["first_progress_update"]["state"] == "done"

    started = setup.client.post(
        "/v1/personal/agent-runs",
        headers={"Authorization": f"Bearer {setup.tokens[engineer]}"},
        json={"goal": "我手上有哪些任务？", "idempotency_key": f"ob-eng:{uuid4()}"},
    )
    assert started.status_code == 202, started.text
    run_id = UUID(started.json()["run_id"])
    with Session(setup.admin) as session, session.begin():
        session.get(AgentRun, run_id).state = "completed"
    eng_done = get(setup, engineer)
    assert eng_done["tracks"][0]["completed"] is True and eng_done["show_card"] is False

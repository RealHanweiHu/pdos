"""Cloud multi-tenant self-registration, workspace invites, and onboarding defaults (P227)."""

import secrets
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select, text, update
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from pdos_next.agent.session.models import TenantAdministrator, ValidationBudget
from pdos_next.core.accounts import sign_in as auth_sign_in
from pdos_next.core.accounts.passwords import hash_password
from pdos_next.core.database import tenant_session
from pdos_next.core.models import (
    AccountEvent,
    Category,
    Grant,
    HumanCredential,
    LoginSession,
    Principal,
    WorkspaceInvite,
    now,
)
from pdos_next.core.service import digest


def secret():
    return "synthetic-" + secrets.token_urlsafe(12)


def login_name(prefix="cloud"):
    return f"{prefix}-{uuid4().hex[:12]}"


def bearer(token):
    return {"Authorization": f"Bearer {token}"}


def reason(response):
    return response.json()["detail"]["reason"]


@pytest.fixture
def owner_env(setup):
    """setup.human as an active tenant administrator with a password session."""
    name, password = login_name("owner"), secret()
    with Session(setup.admin) as s, s.begin():
        s.add(TenantAdministrator(tenant_id=setup.tenant, principal_id=setup.human))
        s.add(
            HumanCredential(
                tenant_id=setup.tenant,
                principal_id=setup.human,
                login_name=name,
                password_hash=hash_password(password),
                password_changed_at=now(),
                created_by=setup.human,
            )
        )
    response = setup.client.post(
        "/v1/auth/sign-in",
        json={"login_name": name, "password": password},
        headers={"X-PDOS-Client-Address": f"synthetic-{uuid4()}"},
    )
    assert response.status_code == 200, response.text
    setup.owner = bearer(response.json()["session_token"])
    return setup


def test_self_registration_creates_isolated_workspace_with_budget_and_category(setup):
    cfg = setup.client.get("/v1/auth/registration-config")
    assert cfg.status_code == 200
    assert cfg.json() == {"self_registration_enabled": True, "min_password_length": 10}

    name, password = login_name("founder"), secret()
    source = f"reg-{uuid4()}"
    res = setup.client.post(
        "/v1/auth/register",
        json={
            "display_name": "云端创始人",
            "login_name": name,
            "password": password,
            "workspace_name": "智能充气泵",
        },
        headers={"X-PDOS-Client-Address": source},
    )
    assert res.status_code == 201, res.text
    token = res.json()["session_token"]
    assert res.json()["idle_timeout_seconds"] == 12 * 3600

    # Session reports admin identity and login name, completely isolated from setup.tenant.
    sess = setup.client.get("/v1/session", headers=bearer(token))
    assert sess.status_code == 200, sess.text
    info = sess.json()
    assert info["administrator"] is True
    assert info["login_name"] == name
    new_principal = UUID(info["principal_id"])
    with Session(setup.admin) as s:
        login_row = s.get(LoginSession, digest(token))
        assert login_row is not None and login_row.principal_id == new_principal
        new_tenant = login_row.tenant_id
    assert new_tenant != setup.tenant

    with Session(setup.admin) as s:
        categories = s.scalars(select(Category).where(Category.tenant_id == new_tenant)).all()
        assert len(categories) == 1
        assert categories[0].name == "智能充气泵"
        assert categories[0].owner_id == new_principal

        grants = s.scalars(select(Grant).where(Grant.tenant_id == new_tenant)).all()
        assert len(grants) == 1
        assert grants[0].principal_id == new_principal
        assert grants[0].can_write is True and grants[0].product_manager is True

        budgets = s.scalars(
            select(ValidationBudget).where(
                ValidationBudget.tenant_id == new_tenant,
                ValidationBudget.requester_id == new_principal,
                ValidationBudget.active.is_(True),
            )
        ).all()
        assert len(budgets) == 1
        from pdos_next.core.category_scope import active_xiaopai_id

        writer = active_xiaopai_id(s, new_tenant)
        assert writer is not None and writer != new_principal
        assert s.get(Principal, writer).kind == "agent"
        for model in (HumanCredential, TenantAdministrator, Grant):
            assert s.scalar(select(model.id).where(model.principal_id == writer)) is None
        expected_usd = auth_sign_in.DEFAULT_ONBOARDING_BUDGET["limit_micro_usd"]
        assert budgets[0].limit_micro_usd == expected_usd
        assert budgets[0].call_limit == auth_sign_in.DEFAULT_ONBOARDING_BUDGET["call_limit"]

        events = s.scalars(
            select(AccountEvent.kind).where(
                AccountEvent.tenant_id == new_tenant, AccountEvent.subject_id == new_principal
            )
        ).all()
        assert "account.self_register" in events

        # P250 ④: the suggested skill packages start enabled, without any qualification.
        from pdos_next.agent.governance.default_skills import DEFAULT_ENABLED_SKILLS
        from pdos_next.agent.session.models import TenantSkillEnablement

        skills = s.scalars(
            select(TenantSkillEnablement).where(TenantSkillEnablement.tenant_id == new_tenant)
        ).all()
        assert {row.skill_key for row in skills} == DEFAULT_ENABLED_SKILLS
        assert all(row.enabled and row.revision == 1 for row in skills)
        assert all(row.qualification_id is None and not row.pilot for row in skills)

    # Duplicate login name is rejected globally across tenants.
    dup = setup.client.post(
        "/v1/auth/register",
        json={"display_name": "重复用户", "login_name": name, "password": secret()},
        headers={"X-PDOS-Client-Address": f"reg-{uuid4()}"},
    )
    assert dup.status_code == 409 and reason(dup) == "LOGIN_NAME_TAKEN"

    # Signing in with the registered credentials works.
    signed = setup.client.post(
        "/v1/auth/sign-in",
        json={"login_name": name, "password": password},
        headers={"X-PDOS-Client-Address": f"signin-{uuid4()}"},
    )
    assert signed.status_code == 200, signed.text


def test_self_registration_toggle_and_rate_limit(setup, monkeypatch):
    monkeypatch.setenv("PDOS_SELF_REGISTRATION_ENABLED", "false")
    cfg = setup.client.get("/v1/auth/registration-config").json()
    assert cfg["self_registration_enabled"] is False
    blocked = setup.client.post(
        "/v1/auth/register",
        json={"display_name": "禁止注册", "login_name": login_name("off"), "password": secret()},
        headers={"X-PDOS-Client-Address": f"reg-{uuid4()}"},
    )
    assert blocked.status_code == 403 and reason(blocked) == "SELF_REGISTRATION_DISABLED"

    monkeypatch.setenv("PDOS_SELF_REGISTRATION_ENABLED", "true")
    shared_source = f"burst-{uuid4()}"
    for i in range(10):
        r = setup.client.post(
            "/v1/auth/register",
            json={
                "display_name": f"批量测试{i}",
                "login_name": login_name(f"burst{i}"),
                "password": secret(),
            },
            headers={"X-PDOS-Client-Address": shared_source},
        )
        assert r.status_code == 201, r.text
    throttled = setup.client.post(
        "/v1/auth/register",
        json={"display_name": "超限测试", "login_name": login_name("burstx"), "password": secret()},
        headers={"X-PDOS-Client-Address": shared_source},
    )
    assert throttled.status_code == 429 and reason(throttled) == "REGISTRATION_THROTTLED"


def test_workspace_invite_join_flow_limits_and_revocation(owner_env):
    listing = owner_env.client.get("/v1/accounts", headers=owner_env.owner)
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert any(cat["id"] == str(owner_env.category) for cat in body["grantable_categories"])
    assert body["default_budget"] == auth_sign_in.DEFAULT_ONBOARDING_BUDGET

    # Create a workspace invite with max_uses=1 and preset category.
    created = owner_env.client.post(
        "/v1/accounts/workspace-invites",
        headers=owner_env.owner,
        json={
            "label": "结构研发入驻",
            "role": "member_write",
            "category_ids": [str(owner_env.category)],
            "max_uses": 1,
            "expires_in_hours": 24,
        },
    )
    assert created.status_code == 201, created.text
    invite_token = created.json()["token"]
    invite_id = created.json()["invite"]["id"]
    assert created.json()["invite"]["status"] == "active"

    # Inspect returns safe public metadata only.
    preview = owner_env.client.post(
        "/v1/auth/workspace-invites/inspect", json={"token": invite_token}
    )
    assert preview.status_code == 200, preview.text
    assert preview.json()["label"] == "结构研发入驻"
    assert preview.json()["role"] == "member_write"
    assert preview.json()["remaining_uses"] == 1
    assert len(preview.json()["category_names"]) == 1

    # Duplicate login name must NOT consume the invite slot.
    owner_sess = owner_env.client.get("/v1/session", headers=owner_env.owner).json()
    existing_login = owner_sess["login_name"]
    dup = owner_env.client.post(
        "/v1/auth/workspace-invites/register",
        json={
            "token": invite_token,
            "display_name": "撞名工程师",
            "login_name": existing_login,
            "password": secret(),
        },
        headers={"X-PDOS-Client-Address": f"join-{uuid4()}"},
    )
    assert dup.status_code == 409 and reason(dup) == "LOGIN_NAME_TAKEN"

    # Join succeeds, assigns non-admin member, preset category grant, and default budget.
    join_login, join_password = login_name("eng"), secret()
    joined = owner_env.client.post(
        "/v1/auth/workspace-invites/register",
        json={
            "token": invite_token,
            "display_name": "张工程师",
            "login_name": join_login,
            "password": join_password,
        },
        headers={"X-PDOS-Client-Address": f"join-{uuid4()}"},
    )
    assert joined.status_code == 201, joined.text
    member_token = joined.json()["session_token"]
    member_headers = bearer(member_token)
    sess = owner_env.client.get("/v1/session", headers=member_headers).json()
    assert sess["administrator"] is False
    member_id = UUID(sess["principal_id"])

    with Session(owner_env.admin) as s:
        login_row = s.get(LoginSession, digest(member_token))
        assert login_row is not None and login_row.tenant_id == owner_env.tenant
        grant = s.scalar(
            select(Grant).where(
                Grant.tenant_id == owner_env.tenant,
                Grant.category_id == owner_env.category,
                Grant.principal_id == member_id,
            )
        )
        assert grant is not None and grant.can_write is True and grant.product_manager is False
        budget = s.scalar(
            select(ValidationBudget).where(
                ValidationBudget.tenant_id == owner_env.tenant,
                ValidationBudget.requester_id == member_id,
                ValidationBudget.active.is_(True),
            )
        )
        assert budget is not None
        assert budget.limit_micro_usd == auth_sign_in.DEFAULT_ONBOARDING_BUDGET["limit_micro_usd"]

    # Second use is rejected as exhausted.
    exhausted = owner_env.client.post(
        "/v1/auth/workspace-invites/register",
        json={
            "token": invite_token,
            "display_name": "第二人",
            "login_name": login_name("eng2"),
            "password": secret(),
        },
        headers={"X-PDOS-Client-Address": f"join-{uuid4()}"},
    )
    assert exhausted.status_code == 409 and reason(exhausted) == "WORKSPACE_INVITE_EXHAUSTED"

    # Creating a second invite and revoking it blocks further use.
    second = owner_env.client.post(
        "/v1/accounts/workspace-invites",
        headers=owner_env.owner,
        json={"label": "待撤销链接", "max_uses": 5, "expires_in_hours": 72},
    )
    assert second.status_code == 201
    second_id = second.json()["invite"]["id"]
    second_token = second.json()["token"]
    revoked = owner_env.client.post(
        f"/v1/accounts/workspace-invites/{second_id}/revoke", headers=owner_env.owner
    )
    assert revoked.status_code == 200 and revoked.json()["invite"]["status"] == "revoked"
    after_revoke = owner_env.client.post(
        "/v1/auth/workspace-invites/inspect", json={"token": second_token}
    )
    assert after_revoke.status_code == 409 and reason(after_revoke) == "WORKSPACE_INVITE_REVOKED"

    # Expired invite check.
    third = owner_env.client.post(
        "/v1/accounts/workspace-invites",
        headers=owner_env.owner,
        json={"label": "将过期链接", "max_uses": 5, "expires_in_hours": 1},
    )
    assert third.status_code == 201
    third_id = UUID(third.json()["invite"]["id"])
    third_token = third.json()["token"]
    with Session(owner_env.admin) as s, s.begin():
        past = now() - timedelta(hours=2)
        s.execute(
            update(WorkspaceInvite)
            .where(WorkspaceInvite.id == third_id)
            .values(created_at=past - timedelta(hours=1), expires_at=past)
        )
    expired = owner_env.client.post(
        "/v1/auth/workspace-invites/inspect", json={"token": third_token}
    )
    assert expired.status_code == 409 and reason(expired) == "WORKSPACE_INVITE_EXPIRED"

    # Revoking first (already exhausted) invite id is still visible in listing.
    listed = owner_env.client.get("/v1/accounts", headers=owner_env.owner).json()
    by_id = {row["id"]: row for row in listed["workspace_invites"]}
    assert by_id[invite_id]["status"] == "exhausted"


def test_admin_one_step_create_account_and_personal_invite_budget_fallback(owner_env):
    # Step 1: Admin creates an account with preset category + default budget in one call.
    res = owner_env.client.post(
        "/v1/accounts",
        headers=owner_env.owner,
        json={
            "display_name": "一步开通产品经理",
            "login_name": login_name("pm"),
            "category_ids": [str(owner_env.category)],
            "role": "product_manager",
            "provision_default_budget": True,
        },
    )
    assert res.status_code == 201, res.text
    data = res.json()
    pm_id = UUID(data["account"]["principal_id"])
    assert data["account"]["has_active_budget"] is True
    assert data["granted_category_ids"] == [str(owner_env.category)]
    assert data["default_budget_provisioned"] is True

    with Session(owner_env.admin) as s:
        grant = s.scalar(
            select(Grant).where(
                Grant.tenant_id == owner_env.tenant,
                Grant.category_id == owner_env.category,
                Grant.principal_id == pm_id,
            )
        )
        assert grant is not None and grant.can_write is True and grant.product_manager is True
        budgets = s.scalars(
            select(ValidationBudget).where(
                ValidationBudget.tenant_id == owner_env.tenant,
                ValidationBudget.requester_id == pm_id,
            )
        ).all()
        assert len(budgets) == 1

    # Accepting the personal invite does NOT duplicate the existing budget.
    accepted = owner_env.client.post(
        "/v1/auth/invitations/accept",
        json={"token": data["link"]["token"], "password": secret()},
    )
    assert accepted.status_code == 200, accepted.text
    with Session(owner_env.admin) as s:
        budgets = s.scalars(
            select(ValidationBudget).where(
                ValidationBudget.tenant_id == owner_env.tenant,
                ValidationBudget.requester_id == pm_id,
            )
        ).all()
        assert len(budgets) == 1

    # Step 2: Account created with provision_default_budget=False still gets default budget
    # auto-provisioned when accepting the invite link (solving walkthrough EN4).
    res2 = owner_env.client.post(
        "/v1/accounts",
        headers=owner_env.owner,
        json={
            "display_name": "延迟预算工程师",
            "login_name": login_name("late"),
            "provision_default_budget": False,
        },
    )
    assert res2.status_code == 201, res2.text
    eng_id = UUID(res2.json()["account"]["principal_id"])
    assert res2.json()["account"]["has_active_budget"] is False
    acc2 = owner_env.client.post(
        "/v1/auth/invitations/accept",
        json={"token": res2.json()["link"]["token"], "password": secret()},
    )
    assert acc2.status_code == 200, acc2.text
    with Session(owner_env.admin) as s:
        budgets2 = s.scalars(
            select(ValidationBudget).where(
                ValidationBudget.tenant_id == owner_env.tenant,
                ValidationBudget.requester_id == eng_id,
                ValidationBudget.active.is_(True),
            )
        ).all()
        assert len(budgets2) == 1


def test_workspace_invite_rls_and_category_owner_boundaries(owner_env):
    # Admin cannot grant a category owned by another person in the same tenant.
    other_cat = uuid4()
    with Session(owner_env.admin) as s, s.begin():
        s.add(
            Category(
                id=other_cat,
                tenant_id=owner_env.tenant,
                name="他人负责品类",
                purpose="边界测试",
                owner_id=owner_env.peer,
            )
        )
    forbidden = owner_env.client.post(
        "/v1/accounts/workspace-invites",
        headers=owner_env.owner,
        json={"label": "越权品类测试", "category_ids": [str(other_cat)]},
    )
    assert forbidden.status_code == 403 and reason(forbidden) == "CATEGORY_GRANT_FORBIDDEN"

    # pdos_next_app cannot read workspace_invites.token_hash; pdos_next_auth cannot directly query.
    with pytest.raises(DBAPIError) as app_err:
        with tenant_session(
            owner_env.engine,
            owner_env.tenant,
            actor_id=owner_env.human,
            requester_id=owner_env.human,
        ) as s:
            s.execute(select(WorkspaceInvite.token_hash)).all()
    assert app_err.value.orig.sqlstate == "42501"

    with owner_env.auth.connect() as conn:
        with pytest.raises(DBAPIError) as auth_err:
            conn.execute(text("SELECT 1 FROM workspace_invites LIMIT 1"))
        assert auth_err.value.orig.sqlstate == "42501"
        conn.rollback()

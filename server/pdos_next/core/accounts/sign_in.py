"""Steps before a tenant is known, on the auth role only (database functions of s0_0856/s0_0955).

The lifetime, idle timeout and throttle limits are enforced inside those functions;
the constants here mirror them for messages and checks, and are never sent to the
database as policy.
"""

import logging
import os
import re
import secrets
from datetime import timedelta

from sqlalchemy import text
from sqlalchemy.orm import Session

from pdos_next.core.clock import now
from pdos_next.core.models import LoginSession
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from . import passwords

logger = logging.getLogger(__name__)

SESSION_LIFETIME = timedelta(days=7)
IDLE_TIMEOUT = timedelta(hours=12)
THROTTLE_MINUTES = 15
REGISTER_THROTTLE_MINUTES = 60
TOUCH_AFTER = timedelta(seconds=60)
TOKEN = re.compile(r"^[A-Za-z0-9_-]{32,128}$")

# Default personal Xiaopai model budget provisioned on cloud onboarding (P227).
# Mirrors schema_s0_0955; administrators may adjust or stop it anytime.
DEFAULT_ONBOARDING_BUDGET = {
    "limit_micro_usd": 5_000_000,
    "input_token_limit": 2_000_000,
    "output_token_limit": 500_000,
    "call_limit": 500,
}


def self_registration_enabled() -> bool:
    raw = os.environ.get("PDOS_SELF_REGISTRATION_ENABLED", "true").strip().lower()
    return raw not in {"0", "false", "off", "no"}


def registration_config() -> dict:
    return {
        "self_registration_enabled": self_registration_enabled(),
        "min_password_length": passwords.MIN_LENGTH,
    }


def _keys(name: str, source: str | None) -> tuple[str, str]:
    # Typed values are hashed before storage, so a password typed into the name
    # field never lands in the throttle ledger.
    return digest("login:" + name), digest("source:" + (source or "unknown"))


def _register_keys(name: str, source: str | None) -> tuple[str, str]:
    return digest("register-login:" + name), digest("register-source:" + (source or "unknown"))


def _issued(token: str, row) -> dict:
    return {
        "session_token": token,
        "expires_at": row["session_expires"].isoformat(),
        "idle_timeout_seconds": row["session_idle"],
    }


def sign_in(auth_engine, login_name: str, password: str, source: str | None) -> dict:
    name = login_name.strip().lower()
    login_key, source_key = _keys(name, source)
    with auth_engine.begin() as connection:
        found = (
            connection.execute(
                text("SELECT * FROM auth_sign_in_lookup(:login, :login_key, :source_key)"),
                {"login": name, "login_key": login_key, "source_key": source_key},
            )
            .mappings()
            .one()
        )
    if found["throttled"]:
        raise DomainError(
            "SIGN_IN_THROTTLED", f"尝试次数过多，请 {THROTTLE_MINUTES} 分钟后再试。", 429
        )
    # An unknown name still pays for one scrypt, so timing does not reveal accounts.
    verified = passwords.verify_password(password, found["found_hash"])
    token = secrets.token_urlsafe(32)
    with auth_engine.begin() as connection:
        if verified:
            issued = (
                connection.execute(
                    text(
                        "SELECT * FROM auth_sign_in_issue(:login_key, :source_key, :tenant, "
                        ":principal, :hash, :token_hash)"
                    ),
                    {
                        "login_key": login_key,
                        "source_key": source_key,
                        "tenant": found["found_tenant"],
                        "principal": found["found_principal"],
                        "hash": found["found_hash"],
                        "token_hash": digest(token),
                    },
                )
                .mappings()
                .one_or_none()
            )
        else:
            connection.execute(
                text("SELECT auth_sign_in_failed(:login_key, :source_key)"),
                {"login_key": login_key, "source_key": source_key},
            )
            issued = None
    if issued is None:
        raise DomainError("SIGN_IN_REJECTED", "登录名或密码不正确。", 401)
    return _issued(token, issued)


def resolve(auth_engine, token: str, *, touch: bool = True) -> LoginSession | None:
    """The current session for a bearer token, or None when ended, expired or idle.

    `touch=False` checks without counting as activity: background refreshes (D371) must
    not keep an unattended tab signed in past its idle timeout (D214)."""
    token_hash = digest(token)
    # The row is read after this session ends; recording activity must not expire it.
    with Session(auth_engine, expire_on_commit=False) as session:
        login = session.get(LoginSession, token_hash)
        instant = now()
        if not login or login.revoked or login.expires_at <= instant:
            return None
        if login.idle_timeout_seconds is not None:
            seen = login.last_seen_at or login.issued_at
            if seen + timedelta(seconds=login.idle_timeout_seconds) <= instant:
                return None
            if touch and seen < instant - TOUCH_AFTER:
                session.execute(text("SELECT auth_session_touch(:h)"), {"h": token_hash})
                session.commit()
        session.expunge(login)
    return login


def peek(auth_engine, token: str) -> bool:
    """Whether a session is still current, without counting as activity.

    Live delivery (D74) re-checks this while a stream stays open, so an idle tab
    cannot keep a session alive past its idle timeout (D214).
    """
    with Session(auth_engine) as session:
        login = session.get(LoginSession, digest(token))
        if login is None:
            return False
        session.expunge(login)
    instant = now()
    if login.revoked or login.expires_at <= instant:
        return False
    if login.idle_timeout_seconds is not None:
        seen = login.last_seen_at or login.issued_at
        if seen + timedelta(seconds=login.idle_timeout_seconds) <= instant:
            return False
    return True


def end_session(auth_engine, token: str) -> bool:
    with auth_engine.begin() as connection:
        return bool(connection.scalar(text("SELECT auth_session_end(:h)"), {"h": digest(token)}))


def _token(value: str) -> str:
    if not TOKEN.fullmatch(value or ""):
        raise DomainError("INVITATION_INVALID", "邀请链接无效，请向管理员索取新的链接。", 404)
    return value


def _workspace_token(value: str) -> str:
    if not TOKEN.fullmatch(value or ""):
        raise DomainError(
            "WORKSPACE_INVITE_INVALID", "团队邀请码无效，请向管理员索取最新的邀请链接。", 404
        )
    return value


STATES = {
    "missing": ("INVITATION_INVALID", "邀请链接无效，请向管理员索取新的链接。", 404),
    "used": ("INVITATION_USED", "此链接已经用过。如需重新设置密码，请联系管理员。", 409),
    "expired": ("INVITATION_EXPIRED", "此链接已过期（72 小时有效），请联系管理员重新发送。", 409),
    "revoked": ("INVITATION_REVOKED", "此链接已被更新的链接取代，请使用最新收到的链接。", 409),
    "inactive": ("INVITATION_INACTIVE", "此账户已停用，请联系管理员。", 409),
}

WORKSPACE_INVITE_STATES = {
    "missing": (
        "WORKSPACE_INVITE_INVALID",
        "团队邀请码无效，请向管理员索取最新的邀请链接。",
        404,
    ),
    "revoked": ("WORKSPACE_INVITE_REVOKED", "此团队邀请链接已撤销，请联系管理员重新生成。", 409),
    "expired": ("WORKSPACE_INVITE_EXPIRED", "此团队邀请链接已过期，请联系管理员重新生成。", 409),
    "exhausted": (
        "WORKSPACE_INVITE_EXHAUSTED",
        "此团队邀请链接的使用名额已满，请联系管理员重新生成。",
        409,
    ),
    "inactive": (
        "WORKSPACE_INVITE_INACTIVE",
        "此团队邀请链接的签发管理员已失效，请联系当前管理员重新生成。",
        409,
    ),
}


def inspect_invitation(auth_engine, token: str) -> dict:
    with auth_engine.begin() as connection:
        row = (
            connection.execute(
                text("SELECT * FROM auth_invitation_view(:h)"), {"h": digest(_token(token))}
            )
            .mappings()
            .one_or_none()
        )
    state = row["invitation_state"] if row else "missing"
    if state != "valid":
        raise DomainError(*STATES[state])
    return {
        "purpose": row["invitation_purpose"],
        "display_name": row["person_name"],
        "login_name": row["person_login"],
        "expires_at": row["invitation_expires"].isoformat(),
    }


def accept_invitation(auth_engine, token: str, password: str) -> dict:
    view = inspect_invitation(auth_engine, token)
    password_hash = passwords.hash_password(passwords.check_password(password, view["login_name"]))
    session_token = secrets.token_urlsafe(32)
    with auth_engine.begin() as connection:
        row = (
            connection.execute(
                text("SELECT * FROM auth_invitation_accept(:h, :password_hash, :session_hash)"),
                {
                    "h": digest(token),
                    "password_hash": password_hash,
                    "session_hash": digest(session_token),
                },
            )
            .mappings()
            .one()
        )
    if row["invitation_state"] != "accepted":
        raise DomainError(*STATES[row["invitation_state"]])
    return _issued(session_token, row)


def _clean_display_name(value: str) -> str:
    cleaned = value.strip()
    if not cleaned or len(cleaned) > 160:
        raise DomainError("VALIDATION_FAILED", "请填写 1–160 字的姓名。", 422)
    return cleaned


def register_workspace(
    auth_engine,
    display_name: str,
    login_name: str,
    password: str,
    workspace_name: str | None,
    source: str | None,
    *,
    engine=None,
) -> dict:
    if not self_registration_enabled():
        raise DomainError(
            "SELF_REGISTRATION_DISABLED",
            "当前环境未开放自助创建工作区，请使用管理员发送的邀请链接。",
            403,
        )
    person_name = _clean_display_name(display_name)
    name = passwords.login_name(login_name)
    checked_password = passwords.check_password(password, name)
    category_name = (workspace_name or "").strip()[:160] or "默认品类"
    login_key, source_key = _register_keys(name, source)
    password_hash = passwords.hash_password(checked_password)
    session_token = secrets.token_urlsafe(32)
    with auth_engine.begin() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT * FROM auth_register_workspace(:login_key, :source_key, "
                    ":display_name, :login_name, :password_hash, :workspace_name, :session_hash)"
                ),
                {
                    "login_key": login_key,
                    "source_key": source_key,
                    "display_name": person_name,
                    "login_name": name,
                    "password_hash": password_hash,
                    "workspace_name": category_name,
                    "session_hash": digest(session_token),
                },
            )
            .mappings()
            .one()
        )
    state = row["reg_state"]
    if state == "throttled":
        raise DomainError(
            "REGISTRATION_THROTTLED",
            f"注册尝试过于频繁，请 {REGISTER_THROTTLE_MINUTES} 分钟后再试。",
            429,
        )
    if state == "login_taken":
        raise DomainError("LOGIN_NAME_TAKEN", "这个登录名已被使用，请换一个。", 409)
    if state != "registered":
        raise DomainError("VALIDATION_FAILED", "注册未完成，请重试。", 400)
    if engine is not None:
        _enable_default_skills(engine, row["session_tenant"], row["session_principal"])
    return _issued(session_token, row)


def _enable_default_skills(engine, tenant, founder) -> None:
    """P250 ④: switch on the suggested skill packages for the new workspace.

    The workspace already exists; if this step fails the founder can still turn the
    same packages on from the skills settings page, so registration is not undone.
    """
    from pdos_next.agent.governance.default_skills import enable_defaults
    from pdos_next.core.database import tenant_session

    try:
        with tenant_session(engine, tenant, actor_id=founder, requester_id=founder) as session:
            enable_defaults(session, tenant)
    except Exception:
        logger.exception("default skill enablement failed for new workspace %s", tenant)


def inspect_workspace_invite(auth_engine, token: str) -> dict:
    with auth_engine.begin() as connection:
        row = (
            connection.execute(
                text("SELECT * FROM auth_workspace_invite_view(:h)"),
                {"h": digest(_workspace_token(token))},
            )
            .mappings()
            .one_or_none()
        )
    state = row["invite_state"] if row else "missing"
    if state != "valid":
        raise DomainError(*WORKSPACE_INVITE_STATES[state])
    return {
        "label": row["invite_label"],
        "role": row["invite_role"],
        "category_names": list(row["category_names"] or []),
        "expires_at": row["invite_expires"].isoformat(),
        "remaining_uses": int(row["remaining_uses"] or 0),
    }


def register_with_workspace_invite(
    auth_engine,
    token: str,
    display_name: str,
    login_name: str,
    password: str,
    source: str | None,
) -> dict:
    raw_token = _workspace_token(token)
    person_name = _clean_display_name(display_name)
    name = passwords.login_name(login_name)
    checked_password = passwords.check_password(password, name)
    login_key, source_key = _register_keys(name, source)
    password_hash = passwords.hash_password(checked_password)
    session_token = secrets.token_urlsafe(32)
    with auth_engine.begin() as connection:
        row = (
            connection.execute(
                text(
                    "SELECT * FROM auth_workspace_invite_register(:login_key, :source_key, "
                    ":token_hash, :display_name, :login_name, :password_hash, :session_hash)"
                ),
                {
                    "login_key": login_key,
                    "source_key": source_key,
                    "token_hash": digest(raw_token),
                    "display_name": person_name,
                    "login_name": name,
                    "password_hash": password_hash,
                    "session_hash": digest(session_token),
                },
            )
            .mappings()
            .one()
        )
    state = row["reg_state"]
    if state == "throttled":
        raise DomainError(
            "REGISTRATION_THROTTLED",
            f"注册尝试过于频繁，请 {REGISTER_THROTTLE_MINUTES} 分钟后再试。",
            429,
        )
    if state == "login_taken":
        raise DomainError("LOGIN_NAME_TAKEN", "这个登录名已被使用，请换一个。", 409)
    if state in WORKSPACE_INVITE_STATES:
        raise DomainError(*WORKSPACE_INVITE_STATES[state])
    if state != "registered":
        raise DomainError("VALIDATION_FAILED", "注册未完成，请重试。", 400)
    return _issued(session_token, row)

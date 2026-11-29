"""Server-bound DingTalk workspace reads and human-confirmed todo actions (P220).

All identity resolution uses the requester's persisted active Binding under ordinary RLS
plus the tenant's active Application and KMS/Keychain secret. Model or browser arguments
never select another user's DingTalk identity, and external writes require an explicit
preview_digest + request_key confirmation.
"""

from dataclasses import asdict
from datetime import UTC, timedelta
from types import SimpleNamespace

from sqlalchemy import select

from pdos_next.agent.governance.policy import egress
from pdos_next.core.clock import now
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .accounts import credential, human
from .models import Application, Binding
from .schemas import (
    CalendarQueryInput,
    DirectoryQueryInput,
    TodoConfirmInput,
    TodoPreviewInput,
    TodoQueryInput,
)

WORKSPACE_DATA_CATEGORIES = ("internal",)


def _p26_record(session, tenant_id, data_categories=WORKSPACE_DATA_CATEGORIES):
    decision = egress(
        session,
        SimpleNamespace(tenant_id=tenant_id, data_categories=data_categories),
        "dingtalk",
        data_categories=data_categories,
    )
    return {**asdict(decision), "checked_at": decision.checked_at.isoformat()}


def _active_app_and_binding(session, ctx, runtime, *, allow_run=False):
    if not allow_run:
        human(session, ctx)
    app = session.scalar(
        select(Application).where(
            Application.tenant_id == ctx.tenant_id,
            Application.active.is_(True),
        )
    )
    if app is None:
        raise DomainError("SOURCE_UNAVAILABLE", "当前租户尚未启用钉钉应用。")
    owner_id = ctx.requester_id if allow_run else ctx.actor_id
    binding = session.scalar(
        select(Binding).where(
            Binding.tenant_id == ctx.tenant_id,
            Binding.application_id == app.id,
            Binding.owner_id == owner_id,
            Binding.active.is_(True),
        )
    )
    if binding is None:
        raise DomainError(
            "FORBIDDEN_SCOPE",
            "请先在 PDOS「设置 → 钉钉与本人账号」绑定本人钉钉账号。",
            403,
        )
    cred = credential(runtime, app)
    return app, binding, cred


def _require_capability(runtime, method_name: str):
    method = getattr(runtime.adapter, method_name, None)
    if not callable(method):
        raise DomainError("SOURCE_UNAVAILABLE", "当前钉钉适配器尚未启用此工作区能力。")
    return method


def _canonical_todo_payload(data: TodoPreviewInput, public_base_url: str, owner_id) -> dict:
    detail_url = (
        f"{public_base_url.rstrip('/')}{data.detail_path}"
        if data.detail_path is not None
        else None
    )
    due_time_ms = (
        int(data.due_time.astimezone(UTC).timestamp() * 1000)
        if data.due_time is not None
        else None
    )
    payload: dict = {
        "action": data.action,
        "owner_id": str(owner_id),
    }
    if data.action == "create":
        payload.update(
            {
                "subject": data.subject.strip(),
                "description": data.description.strip() if data.description else None,
                "due_time_ms": due_time_ms,
                "priority": data.priority,
                "detail_url": detail_url,
            }
        )
    else:
        payload.update(
            {
                "task_id": data.task_id.strip(),
                "subject": data.subject.strip() if data.subject is not None else None,
                "description": data.description.strip() if data.description is not None else None,
                "due_time_ms": due_time_ms,
                "done": data.done,
            }
        )
    return payload


class DingTalkWorkspaceService:
    """Stateless orchestrator bound to a configured ChannelRuntime."""

    def __init__(self, runtime):
        self.runtime = runtime

    def _resolve_union_id(self, app, binding, cred) -> dict:
        profile_fn = _require_capability(self.runtime, "user_profile")
        return profile_fn(app, cred, binding.external_user_id)

    def read_todos(self, session, ctx, query: TodoQueryInput, *, allow_run=False) -> dict:
        app, binding, cred = _active_app_and_binding(
            session, ctx, self.runtime, allow_run=allow_run
        )
        p26 = _p26_record(session, ctx.tenant_id)
        list_fn = _require_capability(self.runtime, "list_todos")
        profile = self._resolve_union_id(app, binding, cred)
        result = list_fn(
            app,
            cred,
            profile["union_id"],
            is_done=query.is_done,
            role_types=tuple(query.role_types) if query.role_types else None,
            next_token=query.next_token,
        )
        return {
            "provider": "dingtalk",
            "taint": "external_untrusted",
            "profile": {"name": profile["name"], "title": profile["title"]},
            "items": result["items"],
            "next_token": result["next_token"],
            "total_count": result["total_count"],
            "p26": p26,
        }

    def read_calendar(self, session, ctx, query: CalendarQueryInput, *, allow_run=False) -> dict:
        app, binding, cred = _active_app_and_binding(
            session, ctx, self.runtime, allow_run=allow_run
        )
        p26 = _p26_record(session, ctx.tenant_id)
        cal_fn = _require_capability(self.runtime, "list_calendar_events")
        current = now().astimezone(UTC)
        start = (query.time_min or current).astimezone(UTC)
        end = (query.time_max or (start + timedelta(days=7))).astimezone(UTC)
        if end <= start:
            raise DomainError("VALIDATION_FAILED", "结束时间必须晚于开始时间。", 422)
        if (end - start) > timedelta(days=90):
            raise DomainError("VALIDATION_FAILED", "单次日程查询窗口不能超过 90 天。", 422)
        profile = self._resolve_union_id(app, binding, cred)
        time_min = start.isoformat().replace("+00:00", "Z")
        time_max = end.isoformat().replace("+00:00", "Z")
        result = cal_fn(
            app,
            cred,
            profile["union_id"],
            time_min=time_min,
            time_max=time_max,
            max_results=query.max_results,
            next_token=query.next_token,
        )
        return {
            "provider": "dingtalk",
            "taint": "external_untrusted",
            "time_min": time_min,
            "time_max": time_max,
            "items": result["items"],
            "next_token": result["next_token"],
            "p26": p26,
        }

    def read_directory(self, session, ctx, query: DirectoryQueryInput, *, allow_run=False) -> dict:
        app, _binding, cred = _active_app_and_binding(
            session, ctx, self.runtime, allow_run=allow_run
        )
        p26 = _p26_record(session, ctx.tenant_id)
        dept_fn = _require_capability(self.runtime, "list_departments")
        members_fn = _require_capability(self.runtime, "list_department_members")
        departments = dept_fn(app, cred, dept_id=query.dept_id)
        members = members_fn(app, cred, dept_id=query.dept_id, cursor=query.cursor, size=query.size)
        return {
            "provider": "dingtalk",
            "taint": "external_untrusted",
            "dept_id": query.dept_id,
            "departments": departments,
            "members": members["items"],
            "has_more": members["has_more"],
            "next_cursor": members["next_cursor"],
            "p26": p26,
        }

    def preview_todo(self, session, ctx, data: TodoPreviewInput) -> dict:
        """T1 preview: validates binding, P26 egress and canonical payload; zero external write."""
        _active_app_and_binding(session, ctx, self.runtime, allow_run=False)
        p26 = _p26_record(session, ctx.tenant_id)
        payload = _canonical_todo_payload(data, self.runtime.public_base_url, ctx.actor_id)
        return {
            "provider": "dingtalk",
            "write_tier": "T1",
            "action": data.action,
            "payload": payload,
            "preview_digest": digest(payload),
            "p26": p26,
            "notice": (
                "本次仅生成预览，尚未向钉钉发起写入。请核对标题、截止时间与内容，"
                "不要包含客户原件或受限私有资料，确认后将以本人绑定身份执行。"
            ),
        }

    def confirm_todo(self, session, ctx, data: TodoConfirmInput) -> dict:
        """T1 human confirmation: checks exact preview_digest before writing to DingTalk."""
        app, binding, cred = _active_app_and_binding(session, ctx, self.runtime, allow_run=False)
        payload = _canonical_todo_payload(data, self.runtime.public_base_url, ctx.actor_id)
        actual_digest = digest(payload)
        if actual_digest != data.preview_digest:
            raise DomainError("VERSION_CONFLICT", "待办预览内容已变化，请重新预览后再确认。")
        p26 = _p26_record(session, ctx.tenant_id)
        profile = self._resolve_union_id(app, binding, cred)
        if data.action == "create":
            create_fn = _require_capability(self.runtime, "create_todo")
            result = create_fn(
                app,
                cred,
                profile["union_id"],
                subject=payload["subject"],
                description=payload["description"],
                due_time_ms=payload["due_time_ms"],
                priority=payload["priority"],
                detail_url=payload["detail_url"],
                source_id=str(data.request_key),
            )
        else:
            update_fn = _require_capability(self.runtime, "update_todo")
            result = update_fn(
                app,
                cred,
                profile["union_id"],
                payload["task_id"],
                subject=payload["subject"],
                description=payload["description"],
                due_time_ms=payload["due_time_ms"],
                done=payload["done"],
            )
        return {
            "provider": "dingtalk",
            "action": data.action,
            "request_key": str(data.request_key),
            "preview_digest": actual_digest,
            "result": result,
            "p26": p26,
        }

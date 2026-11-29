"""Offline tests for P220 DingTalk workspace reads, T1 todo confirmation, and Xiaopai skill."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from pdos_next.agent.domain_bindings.dingtalk_reads import (
    CALENDAR_READ,
    DIRECTORY_READ,
    TODOS_READ,
)
from pdos_next.agent.domain_bindings.skill_catalog import SkillCatalog
from pdos_next.agent.domain_bindings.tools import SKILL_GATED_READS, default_registry
from pdos_next.agent.kernel.disclosure import disclosed_names, skill_operations
from pdos_next.agent.kernel.types import RunScope
from pdos_next.agent.session.conversation_acl import CURRENT_ONLY, READ_TOOLS
from pdos_next.errors import DomainError
from pdos_next.integrations.dingtalk.official import OfficialAdapter
from pdos_next.integrations.dingtalk.ports import ChannelRuntime
from pdos_next.integrations.dingtalk.schemas import (
    CalendarQueryInput,
    DirectoryQueryInput,
    TodoConfirmInput,
    TodoPreviewInput,
    TodoQueryInput,
)
from pdos_next.integrations.dingtalk.workspace import DingTalkWorkspaceService


def _app():
    return SimpleNamespace(
        id=uuid4(),
        tenant_id=uuid4(),
        client_id="ding-client",
        corp_id="ding-corp",
        robot_code="ding-client",
        secret_arn="acs:kms:local:0:secret/pdos-dingtalk-app-secret",
        secret_version="1",
        active=True,
    )


def _adapter(handler):
    client = httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False)
    return OfficialAdapter(
        client,
        "https://pdos.beepump.net/?area=settings&dingtalk_callback=1",
        clock=lambda: 10000,
    )


def test_official_adapter_reads_profile_todos_calendar_directory_and_strips_pii():
    app = _app()
    seen = []

    def handler(request):
        seen.append((request.method, str(request.url)))
        path = request.url.path
        if path == "/v1.0/oauth2/accessToken":
            return httpx.Response(200, json={"accessToken": "app-tok"})
        if path == "/topapi/v2/user/get":
            assert "access_token" not in str(request.url.query)
            return httpx.Response(
                200,
                json={
                    "errcode": 0,
                    "result": {
                        "userid": "staff-1",
                        "unionid": "union-1",
                        "name": "张三",
                        "title": "项目经理",
                        "dept_id_list": [1, 12],
                        "mobile": "13800000000",
                        "email": "secret@example.com",
                        "remark": "private-note",
                        "active": True,
                    },
                },
            )
        if path == "/v1.0/todo/users/union-1/org/tasks/query":
            assert request.headers["x-acs-dingtalk-access-token"] == "app-tok"
            assert json.loads(request.content) == {"isDone": False}
            return httpx.Response(
                200,
                json={
                    "todoCards": [
                        {
                            "taskId": "task-1",
                            "subject": "核对 EVT 样件清单",
                            "isDone": False,
                            "priority": 30,
                            "dueTime": 1796000000000,
                            "executorIds": ["union-1"],
                            "creatorId": "union-1",
                            "source": "dingtalk",
                        }
                    ],
                    "nextToken": "tok-2",
                    "totalCount": 1,
                },
            )
        if path == "/v1.0/calendar/users/union-1/calendars/primary/events":
            assert request.url.params["singleEvents"] == "true"
            return httpx.Response(
                200,
                json={
                    "events": [
                        {
                            "id": "evt-1",
                            "summary": "G1 规格评审会",
                            "start": {"dateTime": "2026-11-28T02:00:00Z"},
                            "end": {"dateTime": "2026-11-28T03:00:00Z"},
                            "status": "confirmed",
                            "isAllDay": False,
                            "location": {"displayName": "三楼会议室"},
                            "organizer": {"displayName": "李四"},
                            "attendees": [{"id": "a"}, {"id": "b"}],
                        }
                    ],
                    "nextToken": None,
                },
            )
        if path == "/topapi/v2/department/listsub":
            return httpx.Response(
                200,
                json={
                    "errcode": 0,
                    "result": [{"dept_id": 12, "name": "硬件研发部", "parent_id": 1}],
                },
            )
        if path == "/topapi/v2/user/list":
            return httpx.Response(
                200,
                json={
                    "errcode": 0,
                    "result": {
                        "has_more": False,
                        "list": [
                            {
                                "userid": "staff-1",
                                "unionid": "union-1",
                                "name": "张三",
                                "title": "项目经理",
                                "dept_id_list": [12],
                                "mobile": "13800000000",
                                "email": "secret@example.com",
                                "job_number": "EMP001",
                                "active": True,
                            }
                        ],
                    },
                },
            )
        raise AssertionError(f"unexpected path {path}")

    dt = _adapter(handler)
    cred = SecretStr("secret")
    profile = dt.user_profile(app, cred, "staff-1")
    assert profile == {
        "userid": "staff-1",
        "union_id": "union-1",
        "name": "张三",
        "title": "项目经理",
        "dept_ids": [1, 12],
        "active": True,
    }
    assert "mobile" not in profile and "email" not in profile

    todos = dt.list_todos(app, cred, "union-1", is_done=False)
    assert todos["total_count"] == 1 and todos["next_token"] == "tok-2"
    assert todos["items"][0]["task_id"] == "task-1"

    events = dt.list_calendar_events(
        app,
        cred,
        "union-1",
        time_min="2026-11-27T00:00:00Z",
        time_max="2026-12-04T00:00:00Z",
    )
    assert events["items"][0]["summary"] == "G1 规格评审会"
    assert events["items"][0]["attendee_count"] == 2

    depts = dt.list_departments(app, cred, dept_id=1)
    assert depts == [{"dept_id": 12, "name": "硬件研发部", "parent_id": 1}]
    members = dt.list_department_members(app, cred, dept_id=12)
    assert members["items"] == [
        {
            "userid": "staff-1",
            "union_id": "union-1",
            "name": "张三",
            "title": "项目经理",
            "dept_ids": [12],
            "active": True,
        }
    ]
    assert seen


def test_official_adapter_todo_write_validates_same_origin_url_and_path_segments():
    app = _app()
    captured = []

    def handler(request):
        if request.url.path == "/v1.0/oauth2/accessToken":
            return httpx.Response(200, json={"accessToken": "app-tok"})
        captured.append((request.method, request.url.path, json.loads(request.content)))
        if request.method == "POST":
            return httpx.Response(
                200,
                json={"id": "todo-new-1", "subject": "跟进试模", "done": False, "priority": 30},
            )
        if request.method == "PUT":
            return httpx.Response(200, json={"result": True})
        raise AssertionError(f"unexpected {request.url}")

    dt = _adapter(handler)
    cred = SecretStr("secret")

    with pytest.raises(DomainError):
        dt.create_todo(
            app,
            cred,
            "union-1",
            subject="越权链接",
            detail_url="https://evil.invalid/steal",
        )
    with pytest.raises(DomainError):
        dt.list_todos(app, cred, "../admin")

    created = dt.create_todo(
        app,
        cred,
        "union-1",
        subject="跟进试模",
        priority=30,
        detail_url="https://pdos.beepump.net/?area=my-work",
        source_id="req-key-1",
    )
    assert created["task_id"] == "todo-new-1"
    assert captured[0][2]["sourceId"] == "req-key-1"
    assert captured[0][2]["detailUrl"] == {
        "pcUrl": "https://pdos.beepump.net/?area=my-work",
        "appUrl": "https://pdos.beepump.net/?area=my-work",
    }

    updated = dt.update_todo(app, cred, "union-1", "todo-new-1", done=True)
    assert updated == {"task_id": "todo-new-1", "updated": True, "done": True}
    assert captured[1] == ("PUT", "/v1.0/todo/users/union-1/tasks/todo-new-1", {"done": True})


class _FakeKms:
    def current_version(self, arn):
        return "1" if arn.endswith("pdos-dingtalk-app-secret") else None

    def value(self, arn, version):
        assert version == "1"
        return SecretStr("secret")


class _FakeSession:
    def __init__(self, *, app, binding, agreement=None, person=None):
        self.app = app
        self.binding = binding
        self.agreement = agreement
        self.person = person

    def get(self, model, identity):
        if model.__name__ == "Principal":
            return self.person
        return None

    def scalar(self, stmt):
        sql = str(stmt)
        if "dingtalk_applications" in sql:
            return self.app
        if "dingtalk_account_bindings" in sql:
            return self.binding
        if "provider_data_agreements" in sql:
            return self.agreement
        return None


def test_workspace_service_enforces_binding_p26_and_two_phase_todo_confirmation(monkeypatch):
    app = _app()
    owner_id = uuid4()
    binding = SimpleNamespace(
        id=uuid4(),
        tenant_id=app.tenant_id,
        application_id=app.id,
        owner_id=owner_id,
        external_user_id="staff-1",
        active=True,
    )
    person = SimpleNamespace(id=owner_id, kind="human", active=True)
    ctx = SimpleNamespace(
        tenant_id=app.tenant_id,
        actor_id=owner_id,
        requester_id=owner_id,
        run_id=None,
        agent_run_id=None,
    )
    monkeypatch.setattr(
        "pdos_next.integrations.dingtalk.accounts.require_context", lambda *_a, **_k: None
    )

    writes = []

    def handler(request):
        if request.url.path == "/v1.0/oauth2/accessToken":
            return httpx.Response(200, json={"accessToken": "app-tok"})
        if request.url.path == "/topapi/v2/user/get":
            return httpx.Response(
                200,
                json={
                    "errcode": 0,
                    "result": {"userid": "staff-1", "unionid": "union-1", "name": "我"},
                },
            )
        if request.url.path == "/v1.0/todo/users/union-1/tasks":
            writes.append(json.loads(request.content))
            return httpx.Response(
                200,
                json={"id": "todo-9", "subject": "同步评审结论", "done": False},
            )
        raise AssertionError(f"unexpected {request.url}")

    runtime = ChannelRuntime(
        kms=_FakeKms(),
        adapter=_adapter(handler),
        public_base_url="https://pdos.beepump.net",
    )
    service = DingTalkWorkspaceService(runtime)

    # Unbound user cannot preview or read.
    unbound_session = _FakeSession(app=app, binding=None, person=person)
    with pytest.raises(DomainError) as exc:
        service.read_todos(unbound_session, ctx, TodoQueryInput())
    assert exc.value.code == "FORBIDDEN_SCOPE"

    # Active provider agreement restricting DingTalk to public-only blocks internal workspace.
    restrictive_agreement = SimpleNamespace(
        id=uuid4(),
        revision=1,
        active=True,
        signed_on=datetime.now(UTC) - timedelta(days=1),
        expires_at=datetime.now(UTC) + timedelta(days=30),
        data_categories=["public"],
        prompt_cache_allowed=True,
    )
    restricted_session = _FakeSession(
        app=app, binding=binding, agreement=restrictive_agreement, person=person
    )
    with pytest.raises(DomainError) as exc:
        service.preview_todo(
            restricted_session, ctx, TodoPreviewInput(action="create", subject="同步评审结论")
        )
    assert exc.value.code == "FORBIDDEN_SCOPE"

    # Normal preview makes ZERO external write requests.
    session = _FakeSession(app=app, binding=binding, person=person)
    preview = service.preview_todo(
        session,
        ctx,
        TodoPreviewInput(
            action="create",
            subject="同步评审结论",
            detail_path="/?area=my-work",
        ),
    )
    assert preview["write_tier"] == "T1"
    assert preview["payload"]["detail_url"] == "https://pdos.beepump.net/?area=my-work"
    assert writes == []

    # Tampered confirm payload is rejected with VERSION_CONFLICT.
    req_key = uuid4()
    with pytest.raises(DomainError) as conflict:
        service.confirm_todo(
            session,
            ctx,
            TodoConfirmInput(
                action="create",
                subject="被篡改的标题",
                detail_path="/?area=my-work",
                preview_digest=preview["preview_digest"],
                request_key=req_key,
            ),
        )
    assert conflict.value.code == "VERSION_CONFLICT"
    assert writes == []

    # Exact confirm executes once with request_key as sourceId.
    confirmed = service.confirm_todo(
        session,
        ctx,
        TodoConfirmInput(
            action="create",
            subject="同步评审结论",
            detail_path="/?area=my-work",
            preview_digest=preview["preview_digest"],
            request_key=req_key,
        ),
    )
    assert confirmed["result"]["task_id"] == "todo-9"
    assert confirmed["p26"]["provider"] == "dingtalk"
    assert len(writes) == 1 and writes[0]["sourceId"] == str(req_key)


def test_dingtalk_workspace_skill_and_tool_surface_invariants():
    registry = default_registry()
    catalog = SkillCatalog()
    catalog.validate_registry(registry)

    skill = catalog.load("dingtalk_workspace", None, lambda *_: True)
    assert skill.key == "dingtalk_workspace"
    assert {TODOS_READ, CALENDAR_READ, DIRECTORY_READ} <= SKILL_GATED_READS
    assert {TODOS_READ, CALENDAR_READ, DIRECTORY_READ} <= CURRENT_ONLY
    assert {TODOS_READ, CALENDAR_READ, DIRECTORY_READ} <= READ_TOOLS

    personal = RunScope(
        tenant_id=uuid4(),
        requester_id=uuid4(),
        writer_id=uuid4(),
        session_id=uuid4(),
        run_id=uuid4(),
        category_id=None,
    )
    zero_skill = set(disclosed_names(registry, "main", (), scope=personal))
    assert not ({TODOS_READ, CALENDAR_READ, DIRECTORY_READ} & zero_skill)

    with_skill = set(disclosed_names(registry, "main", skill_operations([skill]), scope=personal))
    assert {TODOS_READ, CALENDAR_READ, DIRECTORY_READ} <= with_skill
    for name in (TODOS_READ, CALENDAR_READ, DIRECTORY_READ):
        assert registry.get(name).taint == "external"

    # Validate DTO strictness for calendar/directory inputs.
    assert DirectoryQueryInput().dept_id == 1
    assert CalendarQueryInput().max_results == 30
    with pytest.raises(ValidationError):
        CalendarQueryInput(
            time_min=datetime(2026, 11, 28, 0, 0, tzinfo=UTC),
            time_max=datetime(2026, 11, 27, 0, 0, tzinfo=UTC),
        )

"""Internal-app robot HTTPS protocol. No client/runtime is created automatically.

Protocols: official DingTalk receive-message, OAuth/user token, corporate unionId
conversion, robot batchSend/groupMessages and read-status documentation. Transport
is injected; tests use only httpx.MockTransport. No webhook/history fallback.
"""

import base64
import hashlib
import hmac
import json
import re
import time
from urllib.parse import urlencode, urlsplit

import httpx

from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .ports import ExternalIdentity, Members, SingleMessage

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._:@-]{1,200}$")
_MAX_ITEMS = 100


class OfficialAdapter:
    """China internal-app contract; secrets/tokens live only inside this port."""

    group_citations = False
    protocol = "dingtalk-internal-http/v1"

    def __init__(self, client: httpx.Client, redirect_uri: str, *, clock=time.time):
        uri = urlsplit(redirect_uri)
        if (
            uri.scheme != "https"
            or not uri.hostname
            or uri.username
            or uri.password
            or uri.fragment
        ):
            raise ValueError("An explicit HTTPS PDOS callback is required")
        self.client, self.redirect_uri, self.clock = client, redirect_uri, clock

    def _request(self, method, path, *, token=None, legacy=False, **kwargs):
        host = "https://oapi.dingtalk.com" if legacy else "https://api.dingtalk.com"
        headers = {"Accept": "application/json"}
        if token is not None:
            headers["x-acs-dingtalk-access-token"] = token
        try:
            response = self.client.request(
                method, host + path, headers=headers, timeout=8, follow_redirects=False, **kwargs
            )
            if response.status_code != 200 or len(response.content) > 524288:
                raise ValueError("provider response unavailable")
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("provider response invalid")
            return data
        except (httpx.HTTPError, ValueError, UnicodeError):
            # SDK/provider exceptions may echo tokens, code, headers or answer body.
            raise DomainError("SOURCE_UNAVAILABLE", "钉钉协议响应尚未核实。") from None

    @staticmethod
    def _text(value, maximum=200):
        if not isinstance(value, str) or not value or len(value) > maximum:
            raise DomainError("FORBIDDEN_SCOPE", "钉钉固定身份字段缺失或无效。", 403)
        return value

    def _app_token(self, application, credential):
        data = self._request(
            "POST",
            "/v1.0/oauth2/accessToken",
            json={"appKey": application.client_id, "appSecret": credential.get_secret_value()},
        )
        return self._text(data.get("accessToken"), 4096)

    def authorization_url(self, application, state):
        self._text(state, 200)
        return "https://login.dingtalk.com/oauth2/auth?" + urlencode(
            {
                "redirect_uri": self.redirect_uri,
                "response_type": "code",
                "client_id": application.client_id,
                "scope": "openid corpid",
                "corpId": application.corp_id,
                "state": state,
                "prompt": "consent",
            }
        )

    def exchange_identity(self, application, credential, code, state_sha256):
        data = self._request(
            "POST",
            "/v1.0/oauth2/userAccessToken",
            json={
                "clientId": application.client_id,
                "clientSecret": credential.get_secret_value(),
                "code": code.get_secret_value(),
                "grantType": "authorization_code",
            },
        )
        if data.get("corpId") != application.corp_id:
            raise DomainError("FORBIDDEN_SCOPE", "钉钉授权企业与当前登记不一致。", 403)
        profile = self._request(
            "GET", "/v1.0/contact/users/me", token=self._text(data.get("accessToken"), 4096)
        )
        union_id = self._text(profile.get("unionId"))
        # App token resolves the OAuth identity to the actual employee ID in the
        # registered corporation. Never match display name, phone, email or openId.
        member = self._request(
            "POST",
            "/topapi/user/getbyunionid",
            legacy=True,
            # Official legacy cURL form example keeps the token out of request
            # URLs (httpx/access logs otherwise include query strings).
            data={"access_token": self._app_token(application, credential), "unionid": union_id},
        )
        result = member.get("result")
        if (
            member.get("errcode") not in (0, "0")
            or not isinstance(result, dict)
            or result.get("contact_type") not in (0, "0")
        ):
            raise DomainError("FORBIDDEN_SCOPE", "钉钉账号尚未核实为当前企业成员。", 403)
        return ExternalIdentity(
            application.id, application.corp_id, self._text(result.get("userid")), state_sha256
        )

    def verify_message(self, application, credential, body, *, signature, timestamp):
        try:
            if len(body) > 32768 or not timestamp.isascii() or not timestamp.isdecimal():
                raise ValueError("invalid timestamp")
            sent = int(timestamp)
            if abs(int(self.clock() * 1000) - sent) > 3_600_000:
                raise ValueError("expired timestamp")
            secret = credential.get_secret_value().encode()
            expected = base64.b64encode(
                hmac.new(secret, timestamp.encode() + b"\n" + secret, hashlib.sha256).digest()
            ).decode()
            if not hmac.compare_digest(expected, signature):
                raise ValueError("signature mismatch")
            data = json.loads(body)
            if (
                not isinstance(data, dict)
                or data.get("msgtype") != "text"
                or data.get("chatbotCorpId") != application.corp_id
                or data.get("senderCorpId") != application.corp_id
                or data.get("robotCode") != application.robot_code
                or data.get("conversationType") not in ("1", "2")
                or not isinstance(data.get("text"), dict)
                or data.get("errorCode") is not None
            ):
                raise ValueError("wrong app or unsupported message")
            text = self._text(data["text"].get("content"), 8000)
            if not text.strip():
                raise ValueError("empty message")
            values = {
                "application_id": str(application.id),
                "corp_id": application.corp_id,
                "external_user_id": self._text(data.get("senderStaffId")),
                "message_id": self._text(data.get("msgId")),
                "conversation_kind": "direct" if data["conversationType"] == "1" else "group",
                "conversation_id": self._text(data.get("conversationId")),
                "mentioned": data.get("isInAtList") is True,
                "text": text,
            }
            # Only this one verified text reaches the Run. Ignore sessionWebhook,
            # nick/admin claims, media URLs and any conversation context extension.
            return SingleMessage(
                **{**values, "application_id": application.id}, envelope_sha256=digest(values)
            )
        except (ValueError, TypeError, UnicodeError, DomainError):
            raise DomainError("FORBIDDEN_SCOPE", "钉钉单条消息来源验证未通过。", 403) from None

    def members(self, application, credential, conversation_id):
        # The available robot protocol does not supply an atomic complete audience
        # version for sending. Do not invent that authority from atUsers or readUsers.
        return Members(application.id, conversation_id, (), False, "unverified")

    @staticmethod
    def _content(payload):
        if (
            not isinstance(payload, dict)
            or set(payload) - {"target_kind", "target_id", "text", "url"}
            or payload.get("target_kind") not in {"direct", "group"}
        ):
            raise DomainError("FORBIDDEN_SCOPE", "当前协议尚不支持已核全员受众的引文投递。", 403)
        target = OfficialAdapter._text(payload.get("target_id"))
        text = payload.get("text")
        url = payload.get("url")
        if not isinstance(text, str) or len(text) > 20000 or not isinstance(url, str):
            raise DomainError("VALIDATION_FAILED", "钉钉投递正文无效。", 422)
        parsed = urlsplit(url)
        if parsed.scheme != "https" or not parsed.hostname or parsed.username or parsed.password:
            raise DomainError("VALIDATION_FAILED", "继续链接须指向当前 PDOS HTTPS 入口。", 422)
        # Plain text avoids an answer-supplied image/mention being executed by the
        # external renderer. The PDOS deep link remains visible and clickable.
        return target, text + "\n\n" + url

    def send(self, application, credential, request_key, payload):
        target, content = self._content(payload)
        group = payload["target_kind"] == "group"
        data = self._request(
            "POST",
            "/v1.0/robot/groupMessages/send" if group else "/v1.0/robot/oToMessages/batchSend",
            token=self._app_token(application, credential),
            json={
                "robotCode": application.robot_code,
                "msgKey": "sampleText",
                "msgParam": json.dumps({"content": content}, ensure_ascii=False),
                **({"openConversationId": target} if group else {"userIds": [target]}),
            },
        )
        key = self._text(data.get("processQueryKey"))
        excluded = any(
            target in (data.get(field) or [])
            for field in ("invalidStaffIdList", "flowControlledStaffIdList", "filteredStaffIdList")
        )
        return {
            "provider": "dingtalk",
            "message_id": key,
            "payload_sha256": digest(payload),
            "status": "failed" if excluded else "pending",
            "target_kind": payload["target_kind"],
            **({"conversation_id": target} if group else {}),
        }

    def lookup(self, application, credential, request_key):
        # There is no documented query by our UUID. An absent processQueryKey is
        # permanently unknown. Do not send again or scan somebody's chat history.
        return None

    def lookup_receipt(self, application, credential, request_key, receipt):
        if not isinstance(receipt, dict) or receipt.get("provider") != "dingtalk":
            return None
        key = self._text(receipt.get("message_id"))
        group = receipt.get("target_kind") == "group"
        if receipt.get("target_kind") not in {"group", "direct"}:
            return None
        token = self._app_token(application, credential)
        if group:
            data = self._request(
                "POST",
                "/v1.0/robot/groupMessages/query",
                token=token,
                json={
                    "robotCode": application.robot_code,
                    "processQueryKey": key,
                    "openConversationId": self._text(receipt.get("conversation_id")),
                    "maxResults": 1,
                },
            )
        else:
            data = self._request(
                "GET",
                "/v1.0/robot/oToMessages/readStatus",
                token=token,
                params={
                    "robotCode": application.robot_code,
                    "processQueryKey": key,
                },
            )
        state = data.get("sendStatus")
        # Official enum is SUCCESS; its published example also contains SUCESS.
        status = (
            "delivered"
            if state in {"SUCCESS", "SUCESS"}
            else ("failed" if state == "RECALLED" else "pending")
        )
        return {**receipt, "status": status}

    @staticmethod
    def _segment(value, label="参数"):
        if (
            not isinstance(value, str)
            or not _SAFE_SEGMENT.fullmatch(value)
            or ".." in value
        ):
            raise DomainError("VALIDATION_FAILED", f"钉钉{label}格式无效。", 422)
        return value

    @staticmethod
    def _bounded(value, maximum=500):
        if not isinstance(value, str):
            return None
        cleaned = value.strip()
        return cleaned[:maximum] if cleaned else None

    @staticmethod
    def _opt_int(value):
        return value if type(value) is int else None

    def _checked_detail_url(self, detail_url):
        parsed = urlsplit(detail_url)
        expected = urlsplit(self.redirect_uri)
        if (
            parsed.scheme != "https"
            or not parsed.hostname
            or parsed.username is not None
            or parsed.password is not None
            or (parsed.scheme, parsed.netloc.lower())
            != (expected.scheme, expected.netloc.lower())
        ):
            raise DomainError("VALIDATION_FAILED", "待办详情链接须指向当前 PDOS HTTPS 入口。", 422)
        return detail_url

    def user_profile(self, application, credential, external_user_id):
        """Resolve bound corporate userid to unionId and non-sensitive directory fields."""
        userid = self._segment(external_user_id, "员工标识")
        data = self._request(
            "POST",
            "/topapi/v2/user/get",
            legacy=True,
            data={
                "access_token": self._app_token(application, credential),
                "userid": userid,
                "language": "zh_CN",
            },
        )
        result = data.get("result")
        if data.get("errcode") not in (0, "0") or not isinstance(result, dict):
            raise DomainError("SOURCE_UNAVAILABLE", "钉钉成员资料尚未核实。")
        dept_ids = [
            item for item in (result.get("dept_id_list") or []) if type(item) is int
        ][:50]
        # Strip mobile, telephone, email, remark and private profile extensions.
        return {
            "userid": self._text(result.get("userid") or userid),
            "union_id": self._text(result.get("unionid")),
            "name": self._bounded(result.get("name"), 200) or "",
            "title": self._bounded(result.get("title"), 200),
            "dept_ids": dept_ids,
            "active": bool(result.get("active", True)),
        }

    def list_todos(
        self,
        application,
        credential,
        union_id,
        *,
        is_done=None,
        role_types=None,
        next_token=None,
    ):
        """Query the bound user's enterprise DingTalk todos."""
        uid = self._segment(union_id, "用户 unionId")
        body = {}
        if is_done is not None:
            body["isDone"] = bool(is_done)
        if role_types:
            body["roleTypes"] = [list(role_types)]
        if next_token:
            body["nextToken"] = self._bounded(next_token, 500)
        data = self._request(
            "POST",
            f"/v1.0/todo/users/{uid}/org/tasks/query",
            token=self._app_token(application, credential),
            json=body,
        )
        raw_items = data.get("todoCards")
        if not isinstance(raw_items, list):
            raw_items = []
        items = []
        for entry in raw_items[:_MAX_ITEMS]:
            if not isinstance(entry, dict):
                continue
            task_id = self._bounded(entry.get("taskId"), 200)
            subject = self._bounded(entry.get("subject"), 500)
            if not task_id or not subject:
                continue
            executors = [
                value
                for value in (entry.get("executorIds") or [])
                if isinstance(value, str) and value
            ][:20]
            items.append(
                {
                    "task_id": task_id,
                    "subject": subject,
                    "done": bool(entry.get("isDone", False)),
                    "priority": self._opt_int(entry.get("priority")),
                    "due_time_ms": self._opt_int(entry.get("dueTime")),
                    "created_time_ms": self._opt_int(entry.get("createdTime")),
                    "modified_time_ms": self._opt_int(entry.get("modifiedTime")),
                    "source": self._bounded(entry.get("source"), 100),
                    "creator_id": self._bounded(entry.get("creatorId"), 200),
                    "executor_ids": executors,
                }
            )
        return {
            "items": items,
            "next_token": self._bounded(data.get("nextToken"), 500),
            "total_count": self._opt_int(data.get("totalCount")),
        }

    def create_todo(
        self,
        application,
        credential,
        union_id,
        *,
        subject,
        description=None,
        due_time_ms=None,
        priority=20,
        executor_union_ids=(),
        participant_union_ids=(),
        detail_url=None,
        source_id=None,
    ):
        """Create one DingTalk todo for the bound user; sourceId guards idempotency."""
        uid = self._segment(union_id, "用户 unionId")
        clean_subject = self._text(subject.strip(), 500)
        body = {
            "subject": clean_subject,
            "creatorId": uid,
            "priority": priority,
            "executorIds": [
                self._segment(item, "执行人 unionId")
                for item in (executor_union_ids or (uid,))
            ],
        }
        if description is not None and description.strip():
            body["description"] = description.strip()[:2000]
        if due_time_ms is not None:
            body["dueTime"] = int(due_time_ms)
        if participant_union_ids:
            body["participantIds"] = [
                self._segment(item, "参与人 unionId") for item in participant_union_ids
            ]
        if detail_url:
            checked = self._checked_detail_url(detail_url)
            body["detailUrl"] = {"pcUrl": checked, "appUrl": checked}
        if source_id:
            body["sourceId"] = self._segment(str(source_id), "幂等来源标识")
        data = self._request(
            "POST",
            f"/v1.0/todo/users/{uid}/tasks",
            token=self._app_token(application, credential),
            params={"operatorId": uid},
            json=body,
        )
        task_id = self._text(data.get("id"), 200)
        return {
            "task_id": task_id,
            "subject": self._bounded(data.get("subject"), 500) or clean_subject,
            "done": bool(data.get("done", False)),
            "priority": self._opt_int(data.get("priority")) or priority,
            "due_time_ms": self._opt_int(data.get("dueTime")) or due_time_ms,
            "source_id": self._bounded(data.get("sourceId"), 200) or (
                str(source_id) if source_id else None
            ),
        }

    def update_todo(
        self,
        application,
        credential,
        union_id,
        task_id,
        *,
        subject=None,
        description=None,
        due_time_ms=None,
        done=None,
    ):
        """Update an existing DingTalk todo owned/visible to the bound user."""
        uid = self._segment(union_id, "用户 unionId")
        tid = self._segment(task_id, "待办标识")
        body = {}
        if subject is not None and subject.strip():
            body["subject"] = self._text(subject.strip(), 500)
        if description is not None:
            body["description"] = description.strip()[:2000]
        if due_time_ms is not None:
            body["dueTime"] = int(due_time_ms)
        if done is not None:
            body["done"] = bool(done)
        if not body:
            raise DomainError("VALIDATION_FAILED", "待办更新至少包含一项变更字段。", 422)
        data = self._request(
            "PUT",
            f"/v1.0/todo/users/{uid}/tasks/{tid}",
            token=self._app_token(application, credential),
            params={"operatorId": uid},
            json=body,
        )
        if data.get("result") is False:
            raise DomainError("SOURCE_UNAVAILABLE", "钉钉待办更新尚未确认成功。")
        return {
            "task_id": tid,
            "updated": True,
            **({"done": bool(done)} if done is not None else {}),
            **({"subject": body["subject"]} if "subject" in body else {}),
        }

    def list_calendar_events(
        self,
        application,
        credential,
        union_id,
        *,
        time_min,
        time_max,
        max_results=50,
        next_token=None,
    ):
        """Read the bound user's primary DingTalk calendar events."""
        uid = self._segment(union_id, "用户 unionId")
        params = {
            "timeMin": self._text(time_min, 64),
            "timeMax": self._text(time_max, 64),
            "maxResults": max(1, min(int(max_results), _MAX_ITEMS)),
            "singleEvents": "true",
        }
        if next_token:
            params["nextToken"] = self._bounded(next_token, 500)
        data = self._request(
            "GET",
            f"/v1.0/calendar/users/{uid}/calendars/primary/events",
            token=self._app_token(application, credential),
            params=params,
        )
        raw_events = data.get("events")
        if not isinstance(raw_events, list):
            raw_events = []
        items = []
        for entry in raw_events[:_MAX_ITEMS]:
            if not isinstance(entry, dict):
                continue
            event_id = self._bounded(entry.get("id"), 200)
            if not event_id:
                continue
            start_obj = entry.get("start") if isinstance(entry.get("start"), dict) else {}
            end_obj = entry.get("end") if isinstance(entry.get("end"), dict) else {}
            location_obj = (
                entry.get("location") if isinstance(entry.get("location"), dict) else {}
            )
            organizer_obj = (
                entry.get("organizer") if isinstance(entry.get("organizer"), dict) else {}
            )
            attendees = entry.get("attendees") if isinstance(entry.get("attendees"), list) else []
            items.append(
                {
                    "event_id": event_id,
                    "summary": self._bounded(entry.get("summary"), 500) or "（无标题日程）",
                    "start": self._bounded(
                        start_obj.get("dateTime") or start_obj.get("date"), 64
                    ),
                    "end": self._bounded(end_obj.get("dateTime") or end_obj.get("date"), 64),
                    "status": self._bounded(entry.get("status"), 64),
                    "is_all_day": bool(entry.get("isAllDay", False)),
                    "location": self._bounded(location_obj.get("displayName"), 200),
                    "organizer_name": self._bounded(organizer_obj.get("displayName"), 200),
                    "attendee_count": len(attendees),
                }
            )
        return {
            "items": items,
            "next_token": self._bounded(data.get("nextToken"), 500),
        }

    def list_departments(self, application, credential, *, dept_id=1):
        """Read sub-departments from the corporate DingTalk directory."""
        data = self._request(
            "POST",
            "/topapi/v2/department/listsub",
            legacy=True,
            data={
                "access_token": self._app_token(application, credential),
                "dept_id": int(dept_id),
                "language": "zh_CN",
            },
        )
        raw_items = data.get("result")
        if data.get("errcode") not in (0, "0") or not isinstance(raw_items, list):
            raise DomainError("SOURCE_UNAVAILABLE", "钉钉部门列表尚未核实。")
        items = []
        for entry in raw_items[:_MAX_ITEMS]:
            if not isinstance(entry, dict) or type(entry.get("dept_id")) is not int:
                continue
            items.append(
                {
                    "dept_id": entry["dept_id"],
                    "name": self._bounded(entry.get("name"), 200) or "",
                    "parent_id": self._opt_int(entry.get("parent_id")),
                }
            )
        return items

    def list_department_members(self, application, credential, *, dept_id=1, cursor=0, size=50):
        """Read non-sensitive member directory entries for a DingTalk department."""
        data = self._request(
            "POST",
            "/topapi/v2/user/list",
            legacy=True,
            data={
                "access_token": self._app_token(application, credential),
                "dept_id": int(dept_id),
                "cursor": max(0, int(cursor)),
                "size": max(1, min(int(size), 100)),
                "language": "zh_CN",
            },
        )
        result = data.get("result")
        if data.get("errcode") not in (0, "0") or not isinstance(result, dict):
            raise DomainError("SOURCE_UNAVAILABLE", "钉钉部门成员名录尚未核实。")
        raw_list = result.get("list") if isinstance(result.get("list"), list) else []
        items = []
        for entry in raw_list[:_MAX_ITEMS]:
            if not isinstance(entry, dict):
                continue
            userid = self._bounded(entry.get("userid"), 200)
            if not userid:
                continue
            # Strictly exclude mobile, telephone, email, job_number, remark, avatar.
            dept_ids = [
                item for item in (entry.get("dept_id_list") or []) if type(item) is int
            ][:50]
            items.append(
                {
                    "userid": userid,
                    "union_id": self._bounded(entry.get("unionid"), 200),
                    "name": self._bounded(entry.get("name"), 200) or "",
                    "title": self._bounded(entry.get("title"), 200),
                    "dept_ids": dept_ids,
                    "active": bool(entry.get("active", True)),
                }
            )
        return {
            "items": items,
            "has_more": bool(result.get("has_more", False)),
            "next_cursor": self._opt_int(result.get("next_cursor")),
        }

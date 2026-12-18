"""P292: record a project issue or risk, and take it back, through the common command path.

The project issue list (P258) is written by people on its own page (``tracking.record``).
小Pai had no way to write it: ``work.issue.record`` is the T1 command for that, with its own
reverse ``work.issue.withdraw`` — the reporter takes back an issue nobody has followed up, and
the issue leaves every list and count because ``fold_issues`` drops it (the object's own
state, not a side table; P276 item 2). Both run as the named requester with one confirmation;
on the requester's explicit instruction ``work.issue.record`` is done at once with the undo
offered beside it (``instructed_direct``, P250 / P292).

The write itself is ``tracking.record``: the same membership, row security, closed-project
continuation and notification rules as the page. This module adds the receipt, review and
replay binding the command path needs.
"""

from dataclasses import dataclass
from types import SimpleNamespace
from uuid import uuid4

from pdos_next.core.service import command_digest, digest
from pdos_next.errors import DomainError

from . import tracking
from .issue_schemas import PAYLOADS, RECORD, WITHDRAW  # noqa: F401

SUBJECT = "project_issue"
category_lifecycle_fence = True


def intent_per_command(operation):
    """P292: recording the same text again (after a withdraw, or a recurrence) is a new issue.

    Without this the common executor would find the earlier receipt by intent and return it,
    and nothing would be written (agy's P292 review, D.2)."""
    return operation == RECORD


def semantic(payload):
    return payload.model_dump(mode="json", exclude={"confirmation_token"})


def _revision(item):
    # The same count the issue summaries show (``open_issue_summaries``).
    return 1 + len(item["history"])


@dataclass
class Plan:
    session: object
    transaction: object
    fingerprint: str
    project: object
    data: object
    review: dict
    issue: dict | None = None
    confirmation_id: object = None
    used: bool = False


def _require(condition, message, code="VALIDATION_FAILED", status=422):
    if not condition:
        raise DomainError(code, message, status)


def validate(s, ctx, command, product, payload):
    key = ("project-issue-command", digest(vars(ctx)), command_digest(command))
    cached = s.info.get(key)
    if cached is not None and cached.transaction is s.get_transaction() and not cached.used:
        return cached
    project = tracking._scope(s, ctx, product.id, payload.project_id, lock=True)
    # A closed project's open issues were fixed into its closing decision (T2); they are
    # followed up on the page through the continuation rules, not recorded or withdrawn here.
    _require(
        project.status != "closed",
        "项目已结项，问题请在项目页按结项处置跟进。",
        "INVALID_STATE",
        409,
    )
    _require(
        tracking._member(s, ctx, project),
        "请由项目成员登记或撤回问题。",
        "FORBIDDEN_SCOPE",
        403,
    )
    reference = {
        "id": str(project.id),
        "name": project.name,
        "visibility": project.visibility,
    }
    request_key = command.command_id
    if command.operation == RECORD:
        if payload.assignee_id is not None:
            from sqlalchemy import select

            from pdos_next.core.models import Principal
            from pdos_next.domain.projects.team.models import ProjectMember

            person = s.get(Principal, payload.assignee_id)
            member = (
                person is not None
                and person.tenant_id == ctx.tenant_id
                and person.kind == "human"
                and person.active
                and (
                    payload.assignee_id == project.owner_id
                    or s.scalar(
                        select(ProjectMember.id).where(
                            ProjectMember.tenant_id == ctx.tenant_id,
                            ProjectMember.project_id == project.id,
                            ProjectMember.principal_id == payload.assignee_id,
                            ProjectMember.left_at.is_(None),
                        )
                    )
                )
            )
            _require(member, "处理人须是这个项目的在职成员。", "FORBIDDEN_SCOPE", 403)
        data = tracking.ReportIssue(
            kind="issue",
            request_key=request_key,
            **payload.model_dump(exclude={"project_id", "confirmation_token"}, exclude_none=True),
        )
        review = {
            "operation": RECORD,
            "project": reference,
            "after": data.model_dump(mode="json", exclude={"kind", "request_key"}),
            "effect": "在项目“问题”列表登记一条，项目负责人和处理人收到提醒。"
            "登记后、有人跟进之前，可以撤回这一项（不计入问题数）。",
        }
        plan = Plan(s, s.get_transaction(), command_digest(command), project, data, review)
    else:
        item = tracking._target(s, ctx, project, payload.issue.id)
        _require(
            _revision(item) == payload.issue.revision,
            "这条问题之后已有跟进，请刷新。",
            "VERSION_CONFLICT",
            409,
        )
        _require(
            item["origin"] == "logged"
            and item["reporter_id"] == ctx.actor_id
            and not item["history"]
            and item["status"] == "open",
            "只能撤回本人登记、还没有人跟进的问题；已有跟进的请关闭并写明原因。",
            "VERSION_CONFLICT",
            409,
        )
        data = tracking.WithdrawIssue(
            kind="withdraw", request_key=request_key, issue_id=item["id"], reason=payload.reason
        )
        review = {
            "operation": WITHDRAW,
            "project": reference,
            "before": {
                "id": str(item["id"]),
                "type": item["type"],
                "description": item["description"],
                "revision": _revision(item),
            },
            "after": {"state": "withdrawn", "reason": payload.reason},
            "effect": "撤回本人登记有误的这一条：从问题列表和各处计数中去掉，登记与撤回原因保留。",
        }
        plan = Plan(s, s.get_transaction(), command_digest(command), project, data, review, item)
    s.info[key] = plan
    return plan


def preview_view(s, ctx, command, product, payload):
    return validate(s, ctx, command, product, payload).review


def apply_validated(s, ctx, command, product, payload, plan):
    _require(
        plan.session is s
        and plan.transaction is s.get_transaction()
        and plan.fingerprint == command_digest(command)
        and not plan.used,
        "须使用本事务实际核对过的问题材料。",
        "INTEGRITY_MISMATCH",
        409,
    )
    # 小Pai never executes T1: a person's write carries their one confirmation (P241).
    _require(
        plan.confirmation_id is not None,
        "请先查看实际内容，确认一次。",
        "CONFIRMATION_REQUIRED",
        409,
    )
    plan.used = True
    written = tracking.record(s, ctx, product.id, plan.project.id, plan.data)
    if command.operation == RECORD:
        subject_id, revision, status = written["id"], 1, "open"
        result = {"issue_id": str(subject_id), "project_id": str(plan.project.id)}
    else:
        subject_id = plan.issue["id"]
        revision, status = _revision(plan.issue) + 1, "withdrawn"
        result = {
            "issue_id": str(subject_id),
            "project_id": str(plan.project.id),
            "entry_id": str(written["id"]),
        }
    subject = SimpleNamespace(
        id=subject_id,
        revision=revision,
        status=status,
        prepared_receipt_id=uuid4(),
        action_result=result,
        confirmation_id=plan.confirmation_id,
    )
    return subject, SUBJECT, plan.project.visibility


def finalize_receipt(s, ctx, command, product, payload, subject, receipt):
    _require(
        receipt.id == subject.prepared_receipt_id and receipt.subject_type == SUBJECT,
        "问题写入缺少同事务共同回执。",
        "INTEGRITY_MISMATCH",
        409,
    )

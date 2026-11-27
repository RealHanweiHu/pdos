"""“交给小Pai 处理”: a task owner's bounded delegation to 小Pai (D395; design §7.3 第 7 项).

The task's owner hands the task to 小Pai as a result-type work (v1.1 §02.11 WorkRequest):
the owner stays accountable, 小Pai is the delegate, and the result comes back to the
task's own comment thread. Nothing new is invented around it:

- the delegation is the owner's own named message in the task comment thread that
  @-mentions 小Pai, so it starts the one registered 小Pai Run through the same path as
  any @小Pai (Temporal → LangGraph), with the requester = the owner and 小Pai = writer;
- the server freezes a WorkRequest spec from the task itself — subject (task id and
  revision), category / product / project scope, the task's outcomes as outcome_spec,
  the accountable owner, authorization, budget and stop condition — and appends it to
  the Run's dynamic context after the fixed prefix (non-negotiable 2 and 4). Nothing
  in it comes from model output or free text;
- authorization is the owner's current access ∩ 小Pai's tiers: T0 only where qualified,
  T1 as one-confirmation cards in the thread (D394, P64), T2 only prepared with a link
  to the named entry — never executed (DC-11);
- people who can read the task thread see the delegation read-only: its run card,
  public reply and the cards their own access allows. Only the owner may delegate, a
  handover lane cannot, and a closed task cannot be delegated.
"""

from uuid import UUID

from pydantic import Field
from sqlalchemy import select

from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import require_access
from pdos_next.errors import DomainError

XIAOPAI = "@[小Pai](agent)"
PREFIX = "交给小Pai 处理"
OPEN_STATES = frozenset({"proposed", "assigned", "accepted", "in_progress", "submitted"})
MAX_ACTIONS = 20
STOP_CONDITION = "outcome_candidates_ready_or_input_needed"
DEFAULT_GOAL = (
    "请按任务目标和结果要求推进：核对现状、找出缺口，"
    "把需要办理的写入准备成确认卡，需要具名决定的只准备材料并给出正式入口。"
)
SPEC_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": [
        "kind", "version", "label", "how_to_use", "subject", "outcome_spec",
        "accountable_owner", "authorization", "budget", "stop_condition", "visibility",
    ],
    "properties": {
        "kind": {"const": "work_task_delegation"},
        "version": {"const": 1},
        "label": {"type": "string"},
        "how_to_use": {"type": "string"},
        "subject": {
            "type": "object",
            "additionalProperties": False,
            "required": ["type", "title", "revision", "state"],
            "properties": {
                "type": {"const": "work_task"},
                "title": {"type": "string"},
                "revision": {"type": "integer"},
                "state": {"type": "string"},
                "goal": {"type": "string"},
            },
        },
        "outcome_spec": {
            "type": "array",
            "maxItems": 30,
            "items": {
                "type": "object",
                "additionalProperties": False,
                "required": ["key", "text", "required"],
                "properties": {
                    "key": {"type": "string"},
                    "text": {"type": "string"},
                    "required": {"type": "boolean"},
                },
            },
        },
        "accountable_owner": {"type": "string"},
        "authorization": {
            "type": "object",
            "additionalProperties": False,
            "required": ["within", "t0", "t1", "t2"],
            "properties": {
                "within": {"type": "string"},
                "t0": {"type": "string"},
                "t1": {"type": "string"},
                "t2": {"type": "string"},
            },
        },
        "budget": {
            "type": "object",
            "additionalProperties": False,
            "required": ["max_actions"],
            "properties": {"max_actions": {"type": "integer"}},
        },
        "stop_condition": {"type": "string"},
        "visibility": {"type": "string"},
    },
}
HOW_TO_USE = (
    "这是任务负责人把本任务交给你处理时由服务器固定的委托工作（WorkRequest）。"
    "负责人仍是此人，你是受托方；按结果要求推进，结果回到本任务的评论串。"
    "写入只能按档位：自动档直接执行并留回执，一次确认准备确认卡，具名决定只准备材料。"
)


class DelegateRequest(StrictModel):
    task_revision: int = Field(ge=1)
    instruction: str = Field(default="", max_length=1000)
    request_key: UUID
    private_only: bool = False


def _task(s, ctx, project, task_id):
    from pdos_next.domain.projects.work.models import WorkTaskCurrent, WorkTaskVersion

    pointer = s.scalar(
        select(WorkTaskCurrent).where(
            WorkTaskCurrent.tenant_id == ctx.tenant_id,
            WorkTaskCurrent.project_id == project.id,
            WorkTaskCurrent.task_id == task_id,
        )
    )
    version = s.get(WorkTaskVersion, pointer.version_id) if pointer is not None else None
    if version is None:
        raise DomainError("FORBIDDEN_SCOPE", "任务不存在或不可读。", 403)
    return pointer, version


def work_request_spec(task_version, pointer, owner_name):
    """The frozen WorkRequest the Run receives; every field is read from the task row."""
    body = task_version.body or {}
    outcomes = [
        {
            "key": str(item.get("key")),
            "text": str(item.get("text") or "")[:400],
            "required": bool(item.get("required")),
        }
        for item in (body.get("outcomes") or [])[:30]
        if isinstance(item, dict) and item.get("key")
    ]
    subject = {
        "type": "work_task",
        "title": str(body.get("title") or "任务")[:160],
        "revision": int(pointer.revision),
        "state": str(task_version.state),
    }
    if body.get("goal"):
        subject["goal"] = str(body["goal"])[:1000]
    return {
        "kind": "work_task_delegation",
        "version": 1,
        "label": "委托工作（交给小Pai 处理）",
        "how_to_use": HOW_TO_USE,
        "subject": subject,
        "outcome_spec": outcomes,
        "accountable_owner": owner_name,
        "authorization": {
            "within": "负责人当前可读可写范围 ∩ 小Pai 档位，每次写入由服务器重新核对",
            "t0": "仅在已有资格时直接执行，并在评论串留回执与撤回入口",
            "t1": "准备一次确认卡，由有权的人在评论串确认（P64）",
            "t2": "只准备材料并链接正式入口，不执行",
        },
        "budget": {"max_actions": MAX_ACTIONS},
        "stop_condition": STOP_CONDITION,
        "visibility": "任务评论串的读者只读可见：运行卡、公开回复及其本人权限内的确认卡",
    }


def message_body(title, instruction):
    goal = " ".join((instruction or "").split()) or DEFAULT_GOAL
    return f"{XIAOPAI} {PREFIX}「{title}」：{goal}"[:8000]


def is_delegation(body):
    return isinstance(body, str) and body.startswith(f"{XIAOPAI} {PREFIX}「")


def delegate(s, ctx, product_id, project_id, task_id, data: DelegateRequest):
    """`POST …/comments/work_task/{task_id}/delegate`: the owner's own @小Pai with a spec."""
    from pdos_next.core.models import Principal

    from . import service

    project = service._project(s, ctx, product_id, project_id, write=True)
    if not service._full(s, ctx, project):
        raise DomainError("FORBIDDEN_SCOPE", "交接期间不能把任务交给小Pai。", 403)
    pointer, version = _task(s, ctx, project, task_id)
    if version.owner_id != ctx.requester_id or ctx.actor_id != ctx.requester_id:
        raise DomainError("FORBIDDEN_SCOPE", "只有任务负责人本人可以把任务交给小Pai 处理。", 403)
    if version.state not in OPEN_STATES:
        raise DomainError("INVALID_STATE", "已完成或已取消的任务不能再交给小Pai。")
    if pointer.revision != data.task_revision:
        raise DomainError("VERSION_CONFLICT", "任务已更新，请刷新后再交给小Pai。")
    require_access(s, ctx, product_id, write=True)
    owner = s.get(Principal, ctx.requester_id)
    spec = work_request_spec(version, pointer, owner.name if owner else "任务负责人")
    s.info["discussion_delegation"] = {"task_id": str(task_id), "spec": spec}
    try:
        thread = service.comment(
            s,
            ctx,
            product_id,
            project_id,
            "work_task",
            task_id,
            service.NewMessage(
                body=message_body(spec["subject"]["title"], data.instruction),
                request_key=data.request_key,
                agent_private=data.private_only,
            ),
        )
    finally:
        s.info.pop("discussion_delegation", None)
    return {"delegation": spec, "thread": thread}


def attach(s, thread, message):
    """Inside `agent.invoke`: the frozen spec for exactly this task thread, else None."""
    pending = s.info.get("discussion_delegation")
    if not pending or not is_delegation(message.body):
        return None
    if thread.subject_type != "work_task" or str(thread.subject_id) != pending["task_id"]:
        raise DomainError("FORBIDDEN_SCOPE", "委托与任务评论串不一致。", 403)
    return pending["spec"]

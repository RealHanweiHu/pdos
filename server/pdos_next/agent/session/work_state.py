"""Server-owned cross-turn state with verbatim user constraints and human tombstones."""

from copy import deepcopy
from typing import Literal
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

from fastapi import APIRouter, Query, Request
from pydantic import Field, model_validator
from sqlalchemy import select, text

from pdos_next.agent.kernel.wire_layout import PAGE_MATERIAL_BOUNDARY
from pdos_next.core.models import Category, Product, Receipt
from pdos_next.core.schema_base import StrictModel
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .context_corrections import ContextChange
from .models import AgentEvent, AgentRun
from .search_preferences import SearchPreferences
from .search_preferences import defaults as search_defaults
from .session_presentation import _target
from .session_views import _human
from .work_state_models import AgentWorkState
from .work_state_projection import (
    _check_frozen as _check_frozen,
)
from .work_state_projection import (
    _covered as _covered,
)
from .work_state_projection import (
    _project as _project,
)
from .work_state_projection import (
    check_frozen as check_frozen,
)
from .work_state_projection import (
    frozen as frozen,
)
from .work_state_projection import (
    sent as sent,
)

STATE_TOKENS = 1500

COMPLETED_LIMIT = 10



def user_goal(value):
    """The existing composer appends page data; it cannot prove a human instruction."""
    return value.partition(PAGE_MATERIAL_BOUNDARY)[0]

class ChangeInput(StrictModel):
    expected_revision: int = Field(ge=0, strict=True)
    request_key: UUID
    action: Literal[
        "remove_constraint", "exclude_source", "remove_exclusion",
        "set_search_scope", "correct_context",
        # P85 第 6、7 项: the owner adds, confirms or dismisses a constraint, or
        # restores an idle work state. Each is a human-origin version.
        "add_constraint", "confirm_constraint", "dismiss_constraint", "restore_stale",
    ]
    item_id: UUID | None = None
    search_preferences: SearchPreferences | None = None
    context_change: ContextChange | None = None
    text: str | None = Field(default=None, min_length=1, max_length=200)

    @model_validator(mode="after")
    def action_fields(self):
        if self.action in {"add_constraint", "restore_stale"}:
            if (self.item_id is not None or self.search_preferences is not None
                    or self.context_change is not None
                    or (self.text is None) == (self.action == "add_constraint")):
                raise ValueError("添加约束只提供约束文字；恢复工作状态不带其他内容。")
            return self
        if self.text is not None:
            raise ValueError("只有添加约束可以提供约束文字。")
        if self.action == "correct_context":
            if (self.context_change is None or self.item_id is not None
                    or self.search_preferences is not None):
                raise ValueError("纠正须提供显式选择，不能夹带其他携带动作。")
            return self
        if self.context_change is not None:
            raise ValueError("其他携带动作不能夹带纠正条件。")
        if self.action == "set_search_scope":
            if self.item_id is not None or self.search_preferences is None:
                raise ValueError("查找范围修改须提供完整选择，不能修改携带条目。")
        elif self.item_id is None or self.search_preferences is not None:
            raise ValueError("携带条目修改须提供条目编号，不能夹带查找范围选择。")
        return self

def _lock(session, tenant_id, session_id):
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": f"work-state:{tenant_id}:{session_id}"},
    )

def latest(session, session_id):
    return session.scalar(
        select(AgentWorkState)
        .where(AgentWorkState.session_id == session_id)
        .order_by(AgentWorkState.revision.desc())
        .limit(1)
    )

def empty():
    return {
        "root_goal": None,
        "current_goal": None,
        "constraints": [],
        "exclusions": [],
        "removed_constraints": [],
        "focus_objects": [],
        "completed": [],
        "completed_count": 0,
        "candidates": [],
        "unfinished": [],
        "questions": [],
        "skills": [],
        "citations": [],
        "search_preferences": search_defaults(),
    }

def validate_constraints(proposals, goals, removed):
    """No paraphrase, model facts or another conversation can become a user constraint."""
    accepted, rejected = [], []
    if not isinstance(proposals, list) or len(proposals) > 50:
        return [], [{"reason": "invalid_constraint_proposals"}]
    for proposal in proposals:
        if not isinstance(proposal, dict) or set(proposal) != {"run_id", "text"}:
            rejected.append({"reason": "invalid_constraint_shape"})
            continue
        origin, quote = proposal["run_id"], proposal["text"]
        if (
            not isinstance(origin, str)
            or origin not in goals
            or not isinstance(quote, str)
            or not quote.strip()
            or quote not in user_goal(goals[origin])
        ):
            rejected.append({"reason": "not_verbatim_user_fragment"})
            continue
        identity = str(uuid5(NAMESPACE_URL, f"pdos-constraint:{origin}:{quote}"))
        if identity in removed:
            rejected.append({"reason": "removed_by_user", "id": identity})
            continue
        accepted.append({"id": identity, "run_id": origin, "text": quote})
    return accepted, rejected

# Whitespace and edge punctuation do not make a different instruction (D632).
_CONSTRAINT_EDGES = " \t\r\n。．.，,！!？?；;：:、~～…"


def constraint_key(value):
    return " ".join(str(value or "").split()).strip(_CONSTRAINT_EDGES)


def merge_constraints(existing, accepted):
    """One active constraint per wording; returns (constraints, repeat rejections).

    The identity of a verbatim constraint is its turn plus its words, so the same words
    said in several turns ("知道就行" after each answer) used to pile up as separate
    constraints (D632). The earliest copy is kept, unless a later copy is the owner's own
    (added or confirmed), which then takes its place. A repeat proposal is not added and
    is reported as ``duplicate_constraint``.
    """
    kept, position, repeated = [], {}, []
    for item in existing:
        key = constraint_key(item["text"])
        if key not in position:
            position[key] = len(kept)
            kept.append(item)
        elif item.get("origin") and not kept[position[key]].get("origin"):
            kept[position[key]] = item
    for item in accepted:
        key = constraint_key(item["text"])
        if key not in position:
            position[key] = len(kept)
            kept.append(item)
        elif kept[position[key]]["id"] != item["id"]:
            repeated.append({"reason": "duplicate_constraint", "id": item["id"]})
    return kept, repeated


_EDGE_REACH = 8


def wording_identities(goals, text):
    """Every verbatim-constraint identity these words could take in turns already said.

    A removal tombstones one identity, but the same words quoted from another earlier
    turn, or with other edge punctuation, are a different identity, so a later proposal
    would bring the deleted constraint back (D632 ②). Turns said after the removal are
    not covered: saying it again later is the owner's new instruction.
    """
    core = constraint_key(text)
    found = set()
    if not core:
        return found
    for run_id, goal in goals.items():
        own = user_goal(goal)
        start = own.find(core)
        while start != -1:
            end = start + len(core)
            left, right = start, end
            while left > max(0, start - _EDGE_REACH) and own[left - 1] in _CONSTRAINT_EDGES:
                left -= 1
            while right < min(len(own), end + _EDGE_REACH) and own[right] in _CONSTRAINT_EDGES:
                right += 1
            found.update(str(uuid5(NAMESPACE_URL, f"pdos-constraint:{run_id}:{own[a:b]}"))
                         for a in range(left, start + 1) for b in range(end, right + 1))
            start = own.find(core, start + 1)
    return found


def _session_goals(session, session_id, requester_id):
    rows = session.execute(
        select(AgentRun.id, AgentRun.goal).where(
            AgentRun.session_id == session_id,
            AgentRun.requester_id == requester_id,
            AgentRun.trigger == "conversation",
        )
    ).all()
    return {str(row.id): row.goal for row in rows}

def _append(session, run, body, *, origin, key, fingerprint, revision):
    row = AgentWorkState(
        id=uuid4(),
        tenant_id=run.tenant_id,
        owner_id=run.requester_id,
        session_id=run.session_id,
        run_id=run.id if origin == "run" else None,
        origin=origin,
        request_key=key,
        request_sha256=fingerprint,
        revision=revision,
        body=body,
    )
    session.add(row)
    session.flush()
    return row

def record_finish(session, run, result):
    """Same transaction as terminal result, serialized with human edits and safe on replay."""
    # Cancellation/failure may already be staged on the ORM row. Do not flush a
    # terminal state before its memory metadata is ready: terminal Runs are immutable.
    with session.no_autoflush:
        return _record_finish(session, run, result)

def _record_finish(session, run, result):
    if run.trigger != "conversation":
        return result  # Service automations never edit human conversation memory.
    _lock(session, run.tenant_id, run.session_id)
    prior = session.scalar(select(AgentWorkState).where(AgentWorkState.run_id == run.id))
    value = deepcopy(result)
    business = value.get("result")
    proposals = business.pop("context_proposals", {}) if isinstance(business, dict) else {}
    if prior is not None:
        return value
    current = latest(session, run.session_id)
    body = deepcopy(current.body) if current else empty()
    stale = (run.versions.get("work_state") or {}).get("stale")
    if current is not None and stale and stale.get("revision") == current.revision:
        # P85 第 6 项: not restored during this Run, so the idle state stays parked.
        # Owner choices that must never be reset or resurrected are kept.
        body = {**empty(), "search_preferences": deepcopy(current.body.get(
                    "search_preferences", search_defaults())),
                "removed_constraints": list(current.body["removed_constraints"]),
                "_stale_parked": {"revision": stale.get("parked_revision", current.revision)}}
    from .context_corrections import requested

    selection, configured = requested(run)
    if configured and (current.revision if current else 0) == run.versions.get(
        "context_selection_start_revision", -1,
    ):
        if selection:
            body["context_selection"] = selection
        else:
            body.pop("context_selection", None)
    # Human edits after start win, including an explicit clear. Never resurrect them.
    # Only actual conversation goals from this session can prove a proposal.
    rows = session.execute(
        select(AgentRun.id, AgentRun.goal)
        .where(
            AgentRun.session_id == run.session_id,
            AgentRun.requester_id == run.requester_id,
            AgentRun.trigger == "conversation",
        )
        .order_by(AgentRun.created_at, AgentRun.id)
    ).all()
    goals = {str(row.id): row.goal for row in rows}
    accepted, rejected = validate_constraints(
        proposals.get("constraints", []) if isinstance(proposals, dict) else None,
        goals,
        set(body["removed_constraints"]),
    )
    body["constraints"], repeated = merge_constraints(body["constraints"], accepted)
    rejected = [*rejected, *repeated]
    from pdos_next.agent.memory.constraints import admissible, merge_pending, page_material

    pending, paraphrase_rejected = admissible(
        run, proposals.get("paraphrased_constraints") if isinstance(proposals, dict) else None,
        goals, set(body["removed_constraints"]), page_material=page_material(goals),
    )
    if pending:
        merge_pending(body, pending)
    from pdos_next.agent.memory.candidates import admit as admit_memory

    memory_rejected = admit_memory(
        session, run, proposals.get("memory_candidates") if isinstance(proposals, dict) else None,
        goals, page_material=page_material(goals),
    )
    from pdos_next.agent.memory.candidates import discussion_marked
    from pdos_next.agent.memory.constraints import void_pending

    if discussion_marked(run, goals):
        void_pending(body)  # P121 第 8 项: "这只是讨论" also voids unconfirmed constraints.
    rejected = [*rejected, *paraphrase_rejected, *memory_rejected]
    body["root_goal"] = body["root_goal"] or {
        "run_id": str(rows[0].id),
        "text": user_goal(rows[0].goal),
    }
    body["current_goal"] = {"run_id": str(run.id), "text": user_goal(run.goal)}
    focus = {
        (item["kind"], item["id"], item.get("version")): item for item in body["focus_objects"]
    }
    from pdos_next.domain.categories.preproject.models import Proposal
    from pdos_next.domain.projects.models import Project

    models = {"category": Category, "product": Product, "proposal": Proposal, "project": Project}
    for kind in ("category", "product", "proposal", "project"):
        identity = getattr(run, f"{kind}_id", None)
        if identity:
            revision = session.scalar(
                select(models[kind].revision).where(models[kind].id == identity)
            )
            if revision is None:
                raise DomainError("FORBIDDEN_SCOPE", "焦点对象已不可读，不能追加工作状态。")
            for key in list(focus):
                if key[:2] == (kind, str(identity)):
                    del focus[key]
            focus[(kind, str(identity), revision)] = {
                "kind": kind,
                "id": str(identity),
                "version": revision,
                "run_id": str(run.id),
            }
    for ref in run.read_sources:
        key = ("artifact", ref["artifact_id"], ref["expected_revision"])
        focus[key] = {"kind": key[0], "id": key[1], "version": key[2], "run_id": str(run.id)}
    body["focus_objects"] = list(focus.values())
    selection = body.get("context_selection")
    if selection and selection.get("focus"):
        selected = selection["focus"]
        body["focus_objects"] = [ref for ref in body["focus_objects"]
                                 if ref["kind"] not in {"artifact", "source"}]
        body["focus_objects"].append({"kind": "source", "id": selected["object_id"],
            "version": selected["source_revision"], "run_id": str(run.id),
            "title": selected["title"]})
    # These are references to persisted host receipts, never claims from result_json.
    receipts = session.execute(
        select(Receipt.id, Receipt.operation)
        .where(
            Receipt.agent_run_id == run.id,
        )
        .order_by(Receipt.created_at, Receipt.id)
    ).all()
    existing = {item["receipt_id"] for item in body["completed"]}
    added = [
        {"receipt_id": str(row.id), "operation": row.operation, "run_id": str(run.id)}
        for row in receipts
        if str(row.id) not in existing
    ]
    body["completed_count"] += len(added)
    body["completed"] = (body["completed"] + added)[-COMPLETED_LIMIT:]
    events = session.execute(
        select(AgentEvent.id, AgentEvent.body)
        .where(
            AgentEvent.run_id == run.id,
            AgentEvent.body["type"].astext.in_(
                ["domain_candidate", "category_candidate", "snapshot_candidate",
                 "verification_candidate", "skill_loaded"]
            ),
        )
        .order_by(AgentEvent.sequence)
    ).all()
    for identity, event in events:
        if event["type"] == "skill_loaded":
            if event.get("isolation", "main") != "main":
                continue
            skill = {"key": event["key"], "version": event["version"], "run_id": str(run.id)}
            body["skills"] = [item for item in body["skills"] if item["key"] != skill["key"]]
            body["skills"].append(skill)
        else:
            body["candidates"].append({"event_id": str(identity), "run_id": str(run.id)})
    # Only the latest model's unfinished/questions survive, explicitly non-factual.
    body["unfinished"] = value.get("unfinished", body["unfinished"])
    body["questions"] = value.get("questions", body["questions"])
    if run.state in {"queued", "running", "waiting_input", "completed", "partial"}:
        from pdos_next.agent.domain_bindings.execution import scope_for_run
        from pdos_next.agent.enterprise_search import assistant_ledger

        citations = {item["citation_id"]: item for item in body["citations"]}
        for cid, item in assistant_ledger.issued(session, scope_for_run(run)).items():
            origin_cid = item.get("origin_citation_id", cid)
            citations[origin_cid] = {
                "run_id": item.get("origin_run_id", str(run.id)),
                "citation_id": origin_cid,
            }
        body["citations"] = list(citations.values())
    run.versions = {
        **run.versions,
        "work_state_proposals": {
            "accepted": [item["id"] for item in accepted],
            "rejected": rejected,
        },
    }
    _append(
        session,
        run,
        body,
        origin="run",
        key=run.id,
        fingerprint=digest(value),
        revision=(current.revision if current else 0) + 1,
    )
    return value

def change(session, ctx, session_id, data):
    _human(session, ctx, None)
    _target(session, ctx, session_id, None)
    feedback_run = None
    if data.action in {"exclude_source", "correct_context"}:
        # finish locks Run before this advisory lock. Event append/FK locking
        # must follow that same order, even when the current goal changes.
        before = latest(session, session_id)
        if before is not None:
            feedback_run = session.scalar(select(AgentRun).where(
                AgentRun.id == UUID(before.body["current_goal"]["run_id"]),
                AgentRun.session_id == session_id,
                AgentRun.requester_id == ctx.requester_id,
            ).with_for_update())
            if feedback_run is None:
                raise DomainError("FORBIDDEN_SCOPE", "原运行已不可读。")
    _lock(session, ctx.tenant_id, session_id)
    fingerprint = digest(data.model_dump(mode="json", exclude={"request_key"}, exclude_none=True))
    replay = session.scalar(
        select(AgentWorkState).where(
            AgentWorkState.session_id == session_id,
            AgentWorkState.request_key == data.request_key,
        )
    )
    if replay:
        if replay.request_sha256 != fingerprint:
            raise DomainError("DUPLICATE_INTENT_CONFLICT", "请求编号对应不同的携带修改。")
        return _project(session, ctx, replay)
    current = latest(session, session_id)
    if current is None or current.revision != data.expected_revision:
        raise DomainError("VERSION_CONFLICT", "本次携带已变化，请刷新后修改。")
    if data.action in {"exclude_source", "correct_context"} and (
        feedback_run is None or str(feedback_run.id) != current.body["current_goal"]["run_id"]
    ):
        raise DomainError("VERSION_CONFLICT", "当前工作已变化，请刷新后修改。")
    body = deepcopy(current.body)
    identity = str(data.item_id)
    key = "constraints" if data.action == "remove_constraint" else "exclusions"
    from pdos_next.agent.memory import constraints as owner_constraints

    if data.action == "add_constraint":
        owner_constraints.add(body, session_id=session_id,
                              run_id=body["current_goal"]["run_id"], text=data.text)
    elif data.action == "confirm_constraint":
        owner_constraints.confirm(body, identity)
    elif data.action == "dismiss_constraint":
        owner_constraints.dismiss(body, identity)
    elif data.action == "restore_stale":
        _restore(session, current, body)
    elif data.action == "correct_context":
        from .context_corrections import apply

        apply(session, ctx, feedback_run, body, data.context_change)
    elif data.action == "set_search_scope":
        body["search_preferences"] = data.search_preferences.model_dump(mode="json")
    elif data.action == "exclude_source":
        visible_state = _project(session, ctx, current)
        citation = next(
            (item for item in visible_state["citations"] if item["citation_id"] == identity),
            None,
        )
        source = next(
            (
                item
                for item in body["focus_objects"]
                if item["kind"] == "artifact" and item["id"] == identity
            ),
            None,
        )
        # Select only an already carried, currently readable source. No scope expansion.
        visible = visible_state["focus_objects"]
        if citation is None and (source is None or not any(
            item["kind"] == "artifact"
            and item["id"] == identity
            and item["version"] == source["version"]
            for item in visible
        )):
            raise DomainError("FORBIDDEN_SCOPE", "只能排除当前已携带且可读的资料。")
        item = {
            "id": identity, "kind": "citation" if citation else "artifact",
            "reason": "用户标记不相关",
        }
        body["exclusions"] = [old for old in body["exclusions"] if old["id"] != identity] + [item]
    else:
        if not any(item["id"] == identity for item in body[key]):
            raise DomainError("NOT_FOUND", "这条携带记录已不存在。", 404)
        if data.action == "remove_constraint":
            # D632 ②: removing a constraint removes its words, not one turn's copy of them.
            words = next(item["text"] for item in body[key] if item["id"] == identity)
            gone = {item["id"] for item in body[key]
                    if item["id"] == identity or constraint_key(item["text"]) ==
                    constraint_key(words)}
            body[key] = [item for item in body[key] if item["id"] not in gone]
            body["removed_constraints"] = sorted(
                set(body["removed_constraints"]) | gone
                | wording_identities(_session_goals(session, session_id, ctx.requester_id),
                                     words))
        else:
            body[key] = [item for item in body[key] if item["id"] != identity]
    run = session.get(AgentRun, UUID(body["current_goal"]["run_id"]))
    if run is None:
        raise DomainError("FORBIDDEN_SCOPE", "原运行已不可读。")
    row = _append(
        session,
        run,
        body,
        origin="human",
        key=data.request_key,
        fingerprint=fingerprint,
        revision=current.revision + 1,
    )
    if data.action == "exclude_source":
        from .retrieval_feedback import record

        record(session, ctx, feedback_run, row, identity)
    return _project(session, ctx, row)

def _restore(session, current, body):
    """Bring a parked or idle state back as an owner version (P85 第 6 项)."""
    from pdos_next.agent.memory.policy import idle

    parked = body.pop("_stale_parked", None)
    if parked is None:
        if not idle(session, current.created_at)[1]:
            raise DomainError("VERSION_CONFLICT", "工作状态没有闲置，无需恢复。")
        return  # A fresh human version of the same state ends the idle period.
    old = session.scalar(select(AgentWorkState).where(
        AgentWorkState.session_id == current.session_id,
        AgentWorkState.revision == parked["revision"],
    ))
    if old is None:
        raise DomainError("NOT_FOUND", "上次的工作状态已不可读。", 404)
    removed = set(body["removed_constraints"])

    def union(key, identity):
        seen, merged = set(), []
        for item in [*old.body.get(key, []), *body.get(key, [])]:
            value = identity(item)
            if value not in seen:
                seen.add(value)
                merged.append(item)
        return merged

    body["constraints"] = merge_constraints(
        [item for item in union("constraints", lambda item: item["id"])
         if item["id"] not in removed], [])[0]
    body["pending_constraints"] = [
        item for item in union("pending_constraints", lambda item: item["id"])
        if item["id"] not in removed]
    body["focus_objects"] = union(
        "focus_objects", lambda item: (item["kind"], item["id"], item.get("version")))
    body["exclusions"] = union("exclusions", lambda item: item["id"])
    body["candidates"] = union("candidates", lambda item: item["event_id"])
    body["citations"] = union("citations", lambda item: item["citation_id"])
    body["completed"] = union("completed", lambda item: item["receipt_id"])[-COMPLETED_LIMIT:]
    skills = {item["key"]: item for item in [*old.body.get("skills", []), *body["skills"]]}
    body["skills"] = list(skills.values())

def router(*, transaction, context_dependency):
    result = APIRouter()

    @result.get("/v1/personal/agent-sessions/{session_id}/work-state")
    @result.get("/v1/categories/{category_id}/agent-sessions/{session_id}/work-state")
    def reading(session_id: UUID, ctx=context_dependency):
        with transaction(ctx, read_snapshot=True) as session:
            _human(session, ctx, None)
            _target(session, ctx, session_id, None)
            return _project(session, ctx, latest(session, session_id))

    @result.post("/v1/personal/agent-sessions/{session_id}/work-state")
    @result.post("/v1/categories/{category_id}/agent-sessions/{session_id}/work-state")
    def changing(session_id: UUID, data: ChangeInput, ctx=context_dependency):
        with transaction(ctx) as session:
            return change(session, ctx, session_id, data)

    @result.get("/v1/personal/agent-sessions/{session_id}/work-state/context-options")
    @result.get("/v1/categories/{category_id}/agent-sessions/{session_id}/work-state/context-options")
    def context_options(
        session_id: UUID, request: Request, query: str = Query(default="", max_length=120),
        object_id: UUID | None = None, ctx=context_dependency,
    ):
        from .context_corrections import options

        keys = list(request.query_params)
        if set(keys) - {"query", "object_id"} or any(
            len(request.query_params.getlist(key)) != 1 for key in keys
        ):
            raise DomainError("INVALID_PAYLOAD", "资料选择只接受名称或实际对象编号。", 422)
        with transaction(ctx, read_snapshot=True) as session:
            _human(session, ctx, None)
            _target(session, ctx, session_id, None)
            state = latest(session, session_id)
            run = (session.get(AgentRun, UUID(state.body["current_goal"]["run_id"]))
                   if state else None)
            if run is None:
                raise DomainError("FORBIDDEN_SCOPE", "请先打开本人的实际会话。", 403)
            return options(session, ctx, run, query, object_id=object_id)

    return result

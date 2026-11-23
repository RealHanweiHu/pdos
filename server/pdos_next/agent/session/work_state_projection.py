"""Work state projection."""

import json
from copy import deepcopy
from dataclasses import replace
from uuid import UUID

from sqlalchemy import or_, select

from pdos_next.agent.kernel.context_budget import estimate_tokens
from pdos_next.core.models import Receipt
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

from .models import AgentRun, AgentSession
from .search_preferences import SearchPreferences
from .search_preferences import defaults as search_defaults
from .work_state_models import AgentWorkState


def _project(session, ctx, row, *, current_run=None):
    """Resolve source access before exposing identifiers, counts or model-derived notes."""
    from .work_state import STATE_TOKENS, empty

    body = deepcopy(row.body) if row else empty()
    body.setdefault("search_preferences", search_defaults())
    hidden, focus = 0, []
    from .context_restart import access_state

    state_origin = current_run or (
        session.get(AgentRun, UUID(body["current_goal"]["run_id"]))
        if body["current_goal"] else None
    )
    if body.get("_restart_access") and (state_origin is None or access_state(
        session, state_origin, body["_restart_access"],
    ) == "hidden"):
        hidden += 1
    from pdos_next.agent.domain_bindings.project_scope import require_project
    from pdos_next.core.service import require_access, source_for
    from pdos_next.domain.categories.preproject.access import proposal

    for item in body["focus_objects"]:
        try:
            kind, identity = item["kind"], UUID(item["id"])
            if kind == "artifact":
                # The originating run supplies the category/product, never a model proposal.
                origin = session.get(AgentRun, UUID(item["run_id"]))
                if origin is None or origin.reverted_at:
                    raise DomainError("FORBIDDEN_SCOPE", "原运行已不可读。")
                source = source_for(
                    session,
                    replace(ctx, category_id=origin.category_id),
                    origin.product_id,
                    identity,
                )
                item["title"] = source.title
                if source.revision != item["version"]:
                    item["note"] = "资料已更新，使用前须重读"
            elif kind == "proposal":
                proposal(session, ctx, identity)
            elif kind == "project":
                origin = session.get(AgentRun, UUID(item["run_id"]))
                if origin is None or origin.reverted_at:
                    raise DomainError("FORBIDDEN_SCOPE", "原运行已不可读。")
                require_project(session, ctx, identity, origin.product_id)
            elif kind == "product":
                require_access(session, ctx, identity, write=False)
            elif kind == "source":
                continue
            elif kind == "category":
                require_access(session, replace(ctx, category_id=identity), None, write=False)
            focus.append(item)
        except DomainError as error:
            if error.code in {"FORBIDDEN_SCOPE", "NOT_FOUND", "SOURCE_UNAVAILABLE"}:
                hidden += 1
            elif error.code in {"SOURCE_STALE", "VERSION_CONFLICT"}:
                focus.append({**item, "note": "资料已更新，使用前须重读"})
            else:
                raise
    body["focus_objects"] = focus
    visible_sources = {item["id"] for item in focus if item["kind"] == "artifact"}
    ids = [UUID(item["receipt_id"]) for item in body["completed"]]
    readable = (
        set(session.scalars(select(Receipt.id).where(Receipt.id.in_(ids))).all()) if ids else set()
    )
    body["completed"] = [item for item in body["completed"] if UUID(item["receipt_id"]) in readable]
    directory = {"tool": "assistant.citations.read", "has_more": False, "next_cursor": None}
    if body["citations"]:
        from pdos_next.agent.enterprise_search.assistant_inheritance import saved

        origin = session.get(AgentRun, UUID(body["current_goal"]["run_id"]))
        try:
            if origin is None or origin.requester_id != ctx.requester_id:
                raise DomainError("FORBIDDEN_SCOPE", "原引用已不可读。")
            body["citations"], missing_citations, directory, visible_citations = saved(
                session, origin, body["citations"]
            )
            visible_sources.update(visible_citations)
            hidden += int(missing_citations)
        except DomainError as error:
            if error.code not in {"FORBIDDEN_SCOPE", "NOT_FOUND", "SOURCE_UNAVAILABLE"}:
                raise
            hidden += 1
    body["exclusions"] = [item for item in body["exclusions"] if item["id"] in visible_sources]
    if hidden:
        # Notes may have depended on a now-unreadable source; preserve literal human text only.
        for key in ("candidates", "unfinished", "questions", "citations"):
            body[key] = []
    public = {key: val for key, val in body.items()
              if key not in {"removed_constraints", "_restart_access", "_stale_parked"}}
    public.setdefault("pending_constraints", [])
    if current_run is None and row is not None:
        from pdos_next.agent.memory.policy import idle

        days, is_stale, limit = idle(session, row.created_at)
        parked = body.get("_stale_parked")
        if parked or is_stale:
            public["stale"] = {"revision": parked["revision"] if parked else row.revision,
                               "idle_days": days, "limit_days": limit, "parked": bool(parked)}
    public["citation_directory"] = directory
    origin = current_run or (
        session.get(AgentRun, UUID(body["current_goal"]["run_id"]))
        if body["current_goal"] else None
    )
    from .work_state_candidates import project as candidate_metadata

    public["candidates"], missing_candidates = candidate_metadata(
        session, ctx, origin, body["candidates"],
    )
    hidden += int(missing_candidates)
    context = {"kind": "personal", "label": "本人当前可读范围", "scoped": False}
    proposal_id = origin.proposal_id if origin else None
    if origin is not None and current_run is None and not origin.project_id:
        from .session_bindings import current_proposal_id

        conversation = session.get(AgentSession, origin.session_id)
        if conversation is not None:
            proposal_id = current_proposal_id(session, conversation)
    if origin is not None and origin.project_id:
        project = require_project(session, replace(ctx, category_id=origin.category_id),
                                  origin.project_id, origin.product_id)
        context = {"kind": "project", "label": project.name, "scoped": True}
    elif origin is not None and proposal_id:
        target = proposal(session, replace(ctx, category_id=origin.category_id), proposal_id)
        context = {"kind": "proposal", "label": target.title, "scoped": True}
    elif origin is not None and origin.category_id:
        context = {"kind": "category", "label": "当前品类的可读资料", "scoped": False}
    if body.get("context_selection"):
        from .context_corrections import public as correction_public

        public["context_selection"] = correction_public(
            session, ctx, origin, body["context_selection"],
        )
        selection = public["context_selection"]
        if selection["status"] == "available" and selection.get("focus"):
            ref = selection["focus"]
            public["focus_objects"].append({"kind": "source", "id": ref["object_id"],
                "version": ref["source_revision"], "run_id": str(origin.id), "title": ref["title"]})
        elif selection["status"] != "available":
            hidden += 1
    public["search_context"] = context
    public["notes"] = ["部分资料已无权读取或已撤回，相关工作记录已隐藏。"] if hidden else []
    # Completed history is compacted; constraints and focus references remain exact.
    tokens = estimate_tokens(json.dumps(public, ensure_ascii=False))
    return {
        "version": "agent-work-state/v1",
        "revision": row.revision if row else 0,
        "session_id": str(row.session_id) if row else None,
        **public,
        "estimated_tokens": tokens,
        "context_incomplete": tokens > STATE_TOKENS,
        "missing": ["工作状态超过预算，请在本次携带中清理约束或缩小范围。"]
        if tokens > STATE_TOKENS
        else [],
    }

def frozen(session, run, ctx):
    """The exact state version used by a run is immutable, including after skill.load."""
    from .work_state import STATE_TOKENS, latest, user_goal

    value = run.versions.get("work_state")
    if value is None:
        row = latest(session, run.session_id)
        access = deepcopy(row.body.get("_restart_access", {})) if row else {}
        run.versions = {**run.versions, "work_state_access": access,
                        "work_state_access_digest": digest(access)} if access else run.versions
        from pdos_next.agent.memory.policy import idle

        # Only an actual stored version has an activity time; nothing else is idle.
        recorded = getattr(row, "created_at", None)
        days, stale, limit = idle(session, recorded) if recorded else (0, False, 0)
        if row is not None and stale:
            value = _project(session, ctx, None, current_run=run)
            value["search_preferences"] = SearchPreferences.model_validate(
                row.body.get("search_preferences", {})
            ).model_dump(mode="json")
            parked = row.body.get("_stale_parked")
            value["stale"] = {"revision": row.revision, "idle_days": days, "limit_days": limit,
                              **({"parked_revision": parked["revision"]} if parked else {})}
            value["notes"] = [f"上次的工作状态已闲置 {days} 天，没有自动带入；"
                              "需要时可在“本次携带”里一键恢复。"]
        elif row is not None and not _covered(session, run, row.body):
            value = _project(session, ctx, None, current_run=run)
            # These are the owner's source-independent UI choices. Dropping
            # old private context must never reset "current only" to a wider default.
            value["search_preferences"] = SearchPreferences.model_validate(
                row.body.get("search_preferences", {})
            ).model_dump(mode="json")
            value["notes"] = ["旧工作状态未发送：当前运行未绑定其全部来源与出站分类。"]
            value["context_incomplete"] = True
            value["missing"] = ["请从原工作继续，或新建会话明确选择资料。"]
        else:
            value = _project(session, ctx, row, current_run=run)
        from .context_corrections import recheck, requested

        selection, configured = requested(run)
        if configured:
            if selection:
                recheck(session, ctx, run, selection)
                value["context_selection"] = selection
            else:
                value.pop("context_selection", None)
            value["focus_objects"] = [ref for ref in value["focus_objects"]
                                      if ref["kind"] != "source"
                                      and (not selection or ref["kind"] != "artifact")]
            if selection and selection.get("focus"):
                focus = selection["focus"]
                value["focus_objects"].append({"kind": "source", "id": focus["object_id"],
                    "version": focus["source_revision"], "run_id": str(run.id),
                    "title": focus["title"]})
        from .context_restart import carried_body

        if run.continued_from_id is not None or carried_body(session, run):
            from pdos_next.agent.enterprise_search.assistant_inheritance import page
            from pdos_next.agent.enterprise_search.assistant_schemas import CitationsInput

            inherited = page(
                session, run, CitationsInput(),
                excluded={item["id"] for item in value["exclusions"]},
            )
            value["citations"] = inherited["items"]
            value["citation_directory"] = {
                "tool": "assistant.citations.read",
                "has_more": inherited["has_more"], "next_cursor": inherited["next_cursor"],
            }
        else:
            # A reused session ID does not establish a continuation lineage.
            value["citations"] = []
            value["citation_directory"] = {
                "tool": "assistant.citations.read", "has_more": False, "next_cursor": None
            }
        # Pending paraphrases are not constraints until the owner confirms them.
        value.pop("pending_constraints", None)
        value["current_goal"] = {"run_id": str(run.id), "text": user_goal(run.goal)}
        if value["root_goal"] is None:
            value["root_goal"] = value["current_goal"]
        value["session_id"] = str(run.session_id)
        if "requested_search_preferences" in run.versions:
            value["search_preferences"] = SearchPreferences.model_validate(
                run.versions["requested_search_preferences"]
            ).model_dump(mode="json")
        value["estimated_tokens"] = estimate_tokens(json.dumps(value, ensure_ascii=False))
        over = value["estimated_tokens"] > STATE_TOKENS
        value["context_incomplete"] = value["context_incomplete"] or over
        value["missing"] += ["工作状态超过预算，请在本次携带中清理约束或缩小范围。"] if over else []
        run.versions = {**run.versions, "work_state": value, "work_state_digest": digest(value)}
    return value

def sent(session, run, ctx):
    """The frozen state as the model reads it.

    ``stale`` is the server's own record that an idle state was parked: record_finish
    and the carry panel read it from the Run. The model gets the same fact as a note,
    and the field is not in the skill context contract (D616).
    """
    return {key: item for key, item in frozen(session, run, ctx).items() if key != "stale"}

def _covered(session, run, body):
    """A session ID alone must not import another run's private/customer classification."""
    origins = {
        item["run_id"]
        for key in ("constraints", "focus_objects", "completed", "candidates", "citations")
        for item in body[key]
    }
    origins.update(body[key]["run_id"] for key in ("root_goal", "current_goal") if body[key])
    from .context_restart import carried_body, origin_ids

    restored = [UUID(identity) for identity in origin_ids(carried_body(session, run))]
    rows = session.execute(
        select(
            AgentRun.id,
            AgentRun.private_context,
            AgentRun.data_categories,
            AgentRun.customer_identities,
        ).where(
            AgentRun.id.in_([UUID(identity) for identity in origins]),
            or_(AgentRun.session_id == run.session_id, AgentRun.id.in_(restored)),
        )
    ).all()
    if len(rows) != len(origins) or any(
        row.private_context
        and not run.private_context
        or set(row.data_categories) - set(run.data_categories)
        or set(row.customer_identities) - set(run.customer_identities)
        for row in rows
    ):
        return False
    carried = {
        (item["id"], item["version"])
        for item in body["focus_objects"]
        if item["kind"] == "artifact"
    }
    bound = {(ref["artifact_id"], ref["expected_revision"]) for ref in run.read_sources}
    return carried <= bound

def check_frozen(session, run, ctx):
    from pdos_next.agent.enterprise_search.assistant_ledger import one_pass

    # recheck() and _project() each walk the lineage; prove each sealed read once (D268).
    with one_pass(session):
        _check_frozen(session, run, ctx)

def _check_frozen(session, run, ctx):
    from .context_restart import access_state

    access = run.versions.get("work_state_access", {})
    if access and (digest(access) != run.versions.get("work_state_access_digest")
                   or access_state(session, run, access) == "hidden"):
        raise DomainError("CONVERSATION_HISTORY_REVOKED", "原工作读取的资料已无权读取或已撤回。")
    value = run.versions.get("work_state")
    if value and value.get("context_selection"):
        from .context_corrections import recheck

        recheck(session, ctx, run, value["context_selection"])
    if value and value.get("citations"):
        from pdos_next.agent.enterprise_search.assistant_inheritance import recheck

        recheck(session, run, value["citations"])
    if not value or not value["revision"]:
        return
    row = session.scalar(
        select(AgentWorkState).where(
            AgentWorkState.session_id == run.session_id,
            AgentWorkState.revision == value["revision"],
        )
    )
    if row is None:
        raise DomainError("CONVERSATION_HISTORY_REVOKED", "携带的工作状态已不可读。")
    current = _project(session, ctx, row, current_run=run)
    visible = {(item["kind"], item["id"], item["version"])
               for item in current["focus_objects"] if item["kind"] != "source"}
    previous = {(item["kind"], item["id"], item["version"])
                for item in value["focus_objects"] if item["kind"] != "source"}
    if previous - visible:
        raise DomainError("CONVERSATION_HISTORY_REVOKED", "工作状态引用的资料已无权读取或已撤回。")
    # Metadata status transitions do not rewrite an already frozen context.
    # Losing ordinary access to the actual origin does prevent further disclosure.
    previous_candidates = {
        (item["event_id"], item["run_id"]) for item in value.get("candidates", [])
    }
    current_candidates = {
        (item["event_id"], item["run_id"]) for item in current.get("candidates", [])
    }
    if previous_candidates - current_candidates:
        raise DomainError("CONVERSATION_HISTORY_REVOKED", "携带候选的原运行已不可读取。")

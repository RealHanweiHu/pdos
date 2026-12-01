"""Private task memory rebuilt from actual linked Runs, never from browser transcripts."""

import re
from collections import defaultdict, deque
from heapq import nlargest
from types import SimpleNamespace
from uuid import UUID, uuid5

from pydantic import Field
from sqlalchemy import func, select

from pdos_next.agent.domain_bindings.execution import scope_for_run
from pdos_next.agent.governance.run_reconciliation import owner
from pdos_next.core.schema_base import StrictModel
from pdos_next.errors import DomainError

from .models import AgentEvent, AgentRun, AgentSession
from .session_bindings import current_proposal_id

RECENT_TURNS = 3
RECENT_ANSWER_CHARS = 1200
DIRECTORY_CHARS = 120
HISTORY_ANSWER_CHARS = 8000
REVOKED_CODES = frozenset({"FORBIDDEN_SCOPE", "NOT_FOUND", "SOURCE_UNAVAILABLE"})
UPDATED_CODES = frozenset({"SOURCE_STALE", "VERSION_CONFLICT"})
DIRECTORY_USER_CHARS = 240
TERMINAL_STATES = ("completed", "partial", "failed", "cancelled")


def _utc(moment):
    from datetime import UTC

    return moment.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def completed_times(session, runs):
    """When each Run reached its final state, from its own run_state events (D594).

    The Run row keeps only its creation time. A Run without such an event (rows older
    than the event) has no entry, and its turn says null rather than a guessed time.
    """
    if not runs:
        return {}
    rows = session.execute(
        select(AgentEvent.run_id, func.max(AgentEvent.created_at)).where(
            AgentEvent.run_id.in_([run.id for run in runs]),
            AgentEvent.body["type"].astext == "run_state",
            AgentEvent.body["status"].astext.in_(TERMINAL_STATES),
        ).group_by(AgentEvent.run_id)
    )
    return {run_id: _utc(moment) for run_id, moment in rows}


class HistoryInput(StrictModel):
    before: UUID | None = None
    page_size: int = Field(default=10, ge=1, le=25)
    include_research_rows: bool = False
    # Another Session of the same owner (P85). The server checks ownership.
    session_id: UUID | None = None


def prepare(session, ctx, data):
    identity = data.continue_from_run_id
    if identity is None:
        if getattr(data, "context_revision", None) is not None:
            raise DomainError("VALIDATION_FAILED", "资料纠正须从当前会话继续。", 422)
        return data, None
    if (
        data.session_id
        or data.product_id
        or data.proposal_id
        or getattr(data, "project_id", None) is not None
    ):
        raise DomainError(
            "VALIDATION_FAILED",
            "继续工作只需原运行、新目标和可选新增来源，其他范围由服务器沿用。",
            422,
        )
    parent = session.scalar(select(AgentRun).where(AgentRun.id == identity).with_for_update())
    if parent is None:
        raise DomainError("FORBIDDEN_SCOPE", "原工作不在当前可读范围。", 403)
    owner(session, ctx, parent)
    if parent.reverted_at or parent.state not in {"completed", "partial", "failed", "cancelled"}:
        raise DomainError("VERSION_CONFLICT", "原工作尚未结束或已撤回，请先核对原运行。")
    existing = session.scalar(next_turn(parent))
    if existing:
        raise DomainError(
            "VERSION_CONFLICT",
            "原工作已有后续，请打开后续工作继续。",
            detail={"next_run_id": str(existing)},
        )
    conversation = session.scalar(
        # Session keys are immutable. Serialize continuations while permitting
        # the FK KEY SHARE lock used by a concurrent human work-state append.
        select(AgentSession).where(AgentSession.id == parent.session_id)
        .with_for_update(key_share=True)
    )
    if conversation is None or conversation.owner_id != ctx.requester_id:
        raise DomainError("FORBIDDEN_SCOPE", "原会话不在当前本人范围。", 403)
    if parent.proposal_id is not None and parent.proposal_id != current_proposal_id(
        session, conversation
    ):
        raise DomainError("FORBIDDEN_SCOPE", "原工作与当前会话提案范围不一致。")
    from .context_corrections import selected_reads, values
    from .work_state import _lock, latest

    _lock(session, ctx.tenant_id, parent.session_id)
    state = latest(session, parent.session_id)
    expected_context = getattr(data, "context_revision", None)
    if expected_context is not None and (state is None or state.revision != expected_context):
        raise DomainError("VERSION_CONFLICT", "资料条件已变化，请按最新携带重新选择。")
    sources, selection = selected_reads(session, ctx, parent, state, data.sources)
    actual = values(selection)
    parent._explicit_context_binding = {
        "private_context": any(row["private"] for row in actual),
        "data_categories": ["customer_original"]
        if any(row["customer_original"] for row in actual) else [],
    }
    effective = data.model_copy(
        update={
            "session_id": parent.session_id,
            "product_id": parent.product_id,
            "proposal_id": current_proposal_id(session, conversation),
            "project_id": getattr(parent, "project_id", None),
            "sources": sources,
        }
    )
    return effective, parent


def merge_binding(binding, parent):
    if parent is None:
        return binding
    selected = getattr(parent, "_explicit_context_binding", {})
    return SimpleNamespace(
        **{
            **vars(binding),
            "private_context": binding.private_context or parent.private_context
                or selected.get("private_context", False),
            "data_categories": tuple(
                sorted(set(binding.data_categories) | set(parent.data_categories)
                       | set(selected.get("data_categories", [])))
            ),
            "customer_identities": tuple(
                sorted(set(binding.customer_identities) | set(parent.customer_identities))
            ),
        }
    )


def lineage(session, run):
    """One recursive metadata query; ordinary RLS must resolve every ancestor."""
    if run.continued_from_id is None:
        return []
    by_id = _page_lineage(session, run)
    if by_id is None:
        by_id = _lineage_rows(session, [run.continued_from_id])
    else:
        by_id = {identity: SimpleNamespace(**vars(row)) for identity, row in by_id.items()}
    conversation = session.get(AgentSession, run.session_id)
    current_proposal = (
        current_proposal_id(session, conversation) if conversation is not None else None
    )
    if (
        conversation is None
        or conversation.owner_id != run.requester_id
        or current_proposal != run.proposal_id
        and not (run.proposal_id is None and current_proposal is not None)
    ):
        raise DomainError("FORBIDDEN_SCOPE", "原工作与会话当前范围不一致。")
    ordered, identity = [], run.continued_from_id
    while identity is not None:
        row = by_id.get(identity)
        if (
            row is None
            or row.session_id != run.session_id
            or row.requester_id != run.requester_id
            or row.category_id != run.category_id
            or row.product_id != run.product_id
            or (row.proposal_id is not None and row.proposal_id != run.proposal_id)
            or getattr(row, "project_id", None) != getattr(run, "project_id", None)
            or row.reverted_at
            or row.state not in {"completed", "partial", "failed", "cancelled"}
        ):
            raise DomainError("FORBIDDEN_SCOPE", "原工作来源或会话范围已失效，请重新核对。", 403)
        ordered.append(row)
        identity = row.continued_from_id
    return ordered


def _page_lineage(session, run):
    """D757: the ancestor rows of every run a page check covers, read in one query.

    None outside a page check or for a run the page did not cover; ``lineage`` then
    reads them itself. The rows are the ones the single-run query returns for the same
    chain under the same RLS, so the checks in ``lineage`` see the same input.
    """
    from pdos_next.agent.enterprise_search.assistant_ledger import page_memo

    page = page_memo(session)
    if page is None or run.id not in page["covered"]:
        return None
    if page["lineage"] is None:
        starts = sorted({row.continued_from_id for row in page["runs"].values()
                         if row.continued_from_id is not None}, key=str)
        page["lineage"] = _lineage_rows(session, starts) if starts else {}
    return page["lineage"]


def _lineage_rows(session, starts):
    if len(starts) == 1:
        tree = (
            select(AgentRun.id, AgentRun.continued_from_id)
            .where(AgentRun.id == starts[0])
            .cte("conversation_lineage", recursive=True)
        )
        tree = tree.union_all(
            select(AgentRun.id, AgentRun.continued_from_id).join(
                tree, AgentRun.id == tree.c.continued_from_id
            )
        )
    else:
        tree = (
            select(AgentRun.id, AgentRun.continued_from_id)
            .where(AgentRun.id.in_(starts))
            .cte("conversation_lineage", recursive=True)
        )
        tree = tree.union(
            select(AgentRun.id, AgentRun.continued_from_id).join(
                tree, AgentRun.id == tree.c.continued_from_id
            )
        )
    fields = (
        "id",
        "tenant_id",
        "category_id",
        "product_id",
        "proposal_id",
        "project_id",
        "requester_id",
        "writer_id",
        "session_id",
        "cancel_epoch",
        "private_context",
        "data_categories",
        "customer_identities",
        "trigger",
        "goal",
        "state",
        "reverted_at",
        "read_sources",
        "continued_from_id",
    )
    rows = (
        session.execute(
            select(
                *(getattr(AgentRun, key) for key in fields),
                AgentRun.result["summary"].label("summary"),
                AgentRun.result["unfinished"].label("unfinished"),
            ).join(tree, AgentRun.id == tree.c.id)
        )
        .mappings()
        .all()
    )
    by_id = {}
    for raw in rows:
        values = dict(raw)
        values["result"] = {
            "summary": values.pop("summary") or "",
            "unfinished": values.pop("unfinished") or [],
        }
        by_id[values["id"]] = SimpleNamespace(**values)
    return by_id


CLARIFICATIONS_PER_TURN = 6
CLARIFICATION_CHARS = 200


def _clip(value):
    text = " ".join(str(value).split())
    return text if len(text) <= CLARIFICATION_CHARS else text[:CLARIFICATION_CHARS] + "…"


def _answer_text(question, value):
    labels = {option.get("value"): option.get("label") for option in question.get("options") or []
              if isinstance(option, dict)}
    values = value if isinstance(value, list) else [value]
    parts = [labels.get(item) or item for item in values if isinstance(item, str) and item.strip()]
    return "、".join(parts)


def clarifications(session, runs):
    """D742: answered questions and applied mid-run corrections in human input order."""
    from .steering import applied_inputs

    ids = [row.id for row in runs]
    if not ids:
        return {}
    questions = defaultdict(lambda: deque(maxlen=CLARIFICATIONS_PER_TURN))
    steers = defaultdict(lambda: deque(maxlen=CLARIFICATIONS_PER_TURN))
    for entry, event in _answered_events(session, ids):
        for question in event.body.get("questions") or []:
            if not isinstance(question, dict) or question.get("id") not in entry.answers:
                continue
            answer = _answer_text(question, entry.answers[question["id"]])
            if answer and question.get("question"):
                note = f"本轮问过你：{_clip(question['question'])} 你的回答：{_clip(answer)}"
                questions[entry.run_id].append((entry.created_at, entry.id, note))
    for entry in applied_inputs(session, ids):
        note = f"你在本轮处理中补充：{_clip(entry.answers['text'])}"
        steers[entry.run_id].append((entry.created_at, entry.id, note))
    return {
        key: [row[2] for row in sorted([*questions[key], *steers[key]], key=lambda row: row[:2])]
        for key in questions.keys() | steers.keys()
    }


def _answered_events(session, ids):
    """Each answer row with the exact question event it answered, in answer order.

    ``record_answers`` keys an answer ``uuid5(event.id, "answer")``; steers, adoption
    receipts and unpaired rows are left out.
    """
    from .models import AgentInput

    if not ids:
        return []
    asked = {
        uuid5(event.id, "answer"): event
        for event in session.scalars(select(AgentEvent).where(
            AgentEvent.run_id.in_(ids), AgentEvent.body["type"].astext == "needs_input",
        ))
    }
    if not asked:
        return []
    return [
        (entry, asked[entry.id])
        for entry in session.scalars(
            select(AgentInput).where(AgentInput.run_id.in_(ids), AgentInput.id.in_(list(asked)))
            .order_by(AgentInput.created_at, AgentInput.id)
        )
        if isinstance(entry.answers, dict) and entry.run_id == asked[entry.id].run_id
    ]


def answered(session, run):
    """D648: the owner's answers to this Run's questions, for their own thread.

    The same pairing and wording as ``clarifications`` (a clicked option shows its label,
    free text as typed), but whole: the run read is the owner's own record, not model
    context. Read only; a question set nobody answered is not listed.
    """
    answered_sets = []
    for entry, event in _answered_events(session, [run.id]):
        items = [
            {"question_id": question["id"],
             "question": question["question"] if isinstance(question.get("question"), str) else "",
             "answer": text}
            for question in event.body.get("questions") or []
            if isinstance(question, dict) and question.get("id") in entry.answers
            and (text := _answer_text(question, entry.answers[question["id"]]))
        ]
        if items:
            answered_sets.append({"question_sequence": event.sequence,
                                  "answered_at": entry.created_at.isoformat(), "items": items})
    return answered_sets


def classify_turn(session, run, readers, consumer, *, include_research_rows=False,
                  access=None, states=None, clarified=None):
    from .conversation_acl import classify, manifests

    access = manifests(session, [run]) if access is None else access
    states = classify(session, access) if states is None else states
    manifest, state = access[str(run.id)], states[str(run.id)]
    if state == "hidden":
        return {"state": state, "outcome": None}
    notes = []
    if state == "updated":
        notes.append("资料已更新，回答中的事实需重新读取")
    if manifest["prepared"]:
        notes.append("该轮准备过候选，候选以当前页面状态为准")
    if manifest["unverified"]:
        notes.append("以下读取未复核：" + "、".join(manifest["unverified"]))
    notes.extend((clarified or {}).get(run.id, []))
    research = []
    if state == "current":
        for item in manifest["research"]:
            research.append({"job_id": item["job_id"], "status": item["status"],
                             "snapshots": item["snapshots"], "row_count": len(item["ledger"]),
                             **({key: item[key] for key in ("ledger", "coverage", "failures")}
                                if include_research_rows else {})})
    return {"state": state, "outcome": {
        "summary": (run.result or {}).get("summary", ""),
        "unfinished": (run.result or {}).get("unfinished", []),
        "research": research, "notes": notes,
    }}


def _matching_earlier_quotes(question, rows):
    """At most two verbatim user excerpts from the linked, off-page history."""
    from pdos_next.agent.enterprise_search.tokenizer import analyze_query

    from .work_state import user_goal

    parsed = analyze_query(user_goal(question))
    terms = sorted({word for word in (*parsed["terms"], *parsed["codes"]) if len(word) >= 2},
                   key=lambda word: (-len(word), word))
    patterns = [re.compile(re.escape(word), re.IGNORECASE) for word in terms[:16]]
    if not patterns:
        return []

    def matches():
        for row in rows:
            text = user_goal(row.goal)
            hits = [hit for pattern in patterns if (hit := pattern.search(text))]
            if hits:
                # Prefer distinct matches, then longer terms. Ties keep the more recent turn.
                score = (len(hits), sum(len(hit.group()) for hit in hits))
                start = max(0, min(hits[0].start() - DIRECTORY_USER_CHARS // 2,
                                   len(text) - DIRECTORY_USER_CHARS))
                end = start + DIRECTORY_USER_CHARS
                excerpt = (("…" if start else "") + text[start:end]
                           + ("…" if end < len(text) else ""))
                yield score, row, excerpt

    return [(row, quote) for _, row, quote in nlargest(2, matches(), key=lambda item: item[0])]


def memory(
    session, run, *, readers, before=None, page_size=10, include_research_rows=False, layered=True,
    access_out=None, dated=False, recall=False, boundaries=False,
):
    rows = lineage(session, run)
    ancestors = rows
    root = rows[-1] if rows else run
    if before is not None:
        ids = [row.id for row in rows]
        if before not in ids:
            raise DomainError("FORBIDDEN_SCOPE", "历史游标不属于本次工作。", 403)
        rows = rows[ids.index(before) + 1 :]
    page = rows[:page_size]
    earlier = rows[page_size:]
    matches = _matching_earlier_quotes(run.goal, earlier) if recall and layered and earlier else []
    selected = [*page, *(row for row, _ in matches)]
    quotes = {row.id: excerpt for row, excerpt in matches}
    from .conversation_acl import classify, manifests
    from .work_state import user_goal

    access = manifests(session, selected, ancestors=ancestors, consumer=run)
    states = classify(session, access, consumer=run)
    if access_out is not None:
        access_out.update({identity: value for identity, value in access.items()
                           if states[identity] != "hidden"})
    finished = completed_times(session, selected) if dated else {}
    # Directory lines stay one line; their questions are read through conversation.history.
    clarified = clarifications(session, [
        row for index, row in enumerate(selected)
        if row.id not in quotes and states[str(row.id)] != "hidden"
        and not (layered and index >= RECENT_TURNS)
    ])
    turns = []
    for index, row in enumerate(selected):
        if row.id in quotes and states[str(row.id)] == "hidden":
            continue
        classified = classify_turn(
            session, row, readers, scope_for_run(run), include_research_rows=include_research_rows,
            access=access, states=states, clarified=clarified,
        )
        outcome = classified["outcome"]
        directory = layered and index >= RECENT_TURNS
        if outcome is not None:
            limit = DIRECTORY_CHARS if directory else (
                RECENT_ANSWER_CHARS if layered else HISTORY_ANSWER_CHARS
            )
            truncated = len(outcome["summary"]) > limit
            outcome["summary"] = outcome["summary"][:limit]
            if truncated and layered and not directory:
                outcome["summary"] += (
                    "…（已截断，完整内容可用 "
                    "workspace.inspect(kind='conversation_history') 读取）"
                )
            outcome["truncated"] = truncated or directory
            if directory:
                outcome["unfinished"], outcome["research"] = [], []
                outcome["notes"].append("仅显示目录")
        goal = user_goal(row.goal) if recall else row.goal
        if row.id in quotes:
            goal = quotes[row.id]
        elif directory:
            limit = DIRECTORY_USER_CHARS if recall else DIRECTORY_CHARS
            goal = goal[:limit] + ("…" if recall and len(goal) > limit else "")
        turns.append(
            {
                "run_id": str(row.id),
                "goal": goal,
                "status": row.state,
                "historical_outcome": None if row.id in quotes else outcome,
                "outcome_state": classified["state"],
                "sources": [] if classified["state"] == "hidden" or row.id in quotes
                else row.read_sources,
                "original_record": {"run_id": str(row.id), "session_id": str(row.session_id)},
                **({"completed_at": finished.get(row.id)} if dated else {}),
                **({"earlier_match": True} if row.id in quotes else {}),
            }
        )
    from pdos_next.core.models import now

    counts = {}
    if boundaries:
        omitted = len(earlier) - (len(turns) - len(page))
        counts = {"total_turns": len(ancestors), "included_turns": len(turns),
                  "omitted_earlier_turns": omitted}
        if omitted:
            counts["paging_hint"] = (
                "更早的轮次尚未全部展示。请用 next_before 翻阅 "
                "workspace.inspect(kind='conversation_history')。"
            )
    return {
        **counts,
        **({"as_of": _utc(now())} if dated else {}),
        "session_id": str(run.session_id),
        "root_goal": user_goal(root.goal) if recall else root.goal,
        "root_run_id": str(root.id),
        "turns": turns,
        **({"older_turns": len(earlier)} if recall else {}),
        "next_before": str(page[-1].id) if earlier else None,
        "fact_policy": 'Historical answers are dated records, not current domain facts. '
        'outcome_state "updated" means sources changed after that answer; '
        're-read exact objects before relying on its facts. "hidden" means the answer '
        'was withheld because its sources are no longer readable. '
        'Use workspace.inspect(kind="conversation_history") for full earlier answers; '
        'never infer missing constraints.',
    }


def next_turn(run):
    return select(AgentRun.id, AgentRun.goal, AgentRun.intent_key).where(
        AgentRun.session_id == run.session_id,
        (AgentRun.continued_from_id == run.id)
        | (AgentRun.versions["draft_discussion_from_id"].astext == str(run.id)),
    ).limit(1)


def links(session, run):
    child = session.scalar(next_turn(run))
    return {
        "previous_run_id": str(run.continued_from_id)
        if run.continued_from_id
        else run.versions.get("draft_discussion_from_id"),
        "next_run_id": str(child) if child else None,
    }

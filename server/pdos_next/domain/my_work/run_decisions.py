"""要我决定 · 小Pai 运行分组（D78，P77）。

Pending candidates and unanswered questions from the caller's own 小Pai runs, grouped
by run. Each category is read in its own category read snapshot, and candidate state
comes from the same projection as the category candidate read (`project_rows`). This
module never previews, writes, resumes or answers anything.
"""

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from contextvars import copy_context
from dataclasses import replace
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import String, all_, cast, event, func, literal, or_, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import defer, load_only

from pdos_next.core.agent_records import AgentEvent, AgentRun
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Artifact, Category, Receipt, RequestKey
from pdos_next.core.request_proof import request_proof
from pdos_next.core.run_waits import current_wait_answered, wait_events
from pdos_next.domain.categories.preproject.models import PreparedCandidate, Proposal
from pdos_next.domain.my_work.views import _heads, _personal
from pdos_next.errors import DomainError

VERSION = "personal-run-decisions/v1"
RUN_LIMIT = 30
WINDOW_READS = 5
# P273 (D902②): keep standalone run-decisions fan-out bounded to avoid pool starvation.
CATEGORY_WORKERS = 2
# D798: a package nobody acted on for this long is folded away, not counted as waiting.
AGED_DAYS = 14
SET_ASIDE_LIMIT = 50
EVENT_LIMIT = 200
CANDIDATE_TYPES = ("domain_candidate", "snapshot_candidate", "verification_candidate")
# Literal predicate matching partial index ix_agent_run_events_candidate_decisions so
# PostgreSQL can use the partial index even under prepared/generic query plans.
CANDIDATE_TYPE_PREDICATE = text(
    "agent_run_events.body->>'type' IN "
    "('domain_candidate','snapshot_candidate','verification_candidate')"
)
# waiting_input without a question: reconciliation or an unavailable model, not a question.
REVIEW_CODES = frozenset({"EXTERNAL_OUTCOME_UNKNOWN", "SOURCE_UNAVAILABLE"})
# These candidates have their own multi-step entry; they never join a package.
SEPARATE_KINDS = frozenset({"work_followup", "verification_preparation"})
PACKAGE_TIERS = frozenset({"T0", "T1"})


@contextmanager
def _open(engine, ctx, category_id=None):
    with tenant_session(
        engine,
        ctx.tenant_id,
        actor_id=ctx.actor_id,
        requester_id=ctx.requester_id,
        category_id=category_id,
        read_snapshot=True,
    ) as session:
        # The identity map holds rows weakly. Every candidate check let go of its
        # category, proposal and source rows, so the next candidate selected them
        # again: 1,645 statements for 47 runs (D796). One read snapshot cannot see a
        # newer row anyway, so keeping them for this read changes no result.
        held = []
        event.listen(session, "loaded_as_persistent", lambda _session, row: held.append(row))
        yield session


# D902: a run's version record and final result are JSON documents of tens of kilobytes
# each. Loading whole rows cost ~0.2 s per category to decompress and parse them (EXPLAIN
# 27 ms, the same statement 260 ms on the preview). The cards never read the result
# (raiseload: a later use fails loudly). Only a run waiting for my answer reads its version
# record for its source check. _question_page loads those versions together.
_RUN_CARD = (defer(AgentRun.versions), defer(AgentRun.result, raiseload=True))


def _mine(ctx):
    return (
        AgentRun.tenant_id == ctx.tenant_id,
        AgentRun.requester_id == ctx.requester_id,
        AgentRun.reverted_at.is_(None),
        AgentRun.state != "cancelled",
        or_(AgentRun.proposal_id.is_(None), AgentRun.proposal_id.in_(select(Proposal.id))),
    )


def _undecided(ctx, known_keys=None):
    """A current-epoch candidate event whose frozen request this person has not sent yet.

    Only a prefilter: the projection below decides the actual state.
    When ``known_keys`` is preloaded in the same read snapshot, pass it directly to avoid
    evaluating the correlated ``request_keys`` RLS anti-join per run.
    """
    conditions = [
        AgentEvent.tenant_id == AgentRun.tenant_id,
        AgentEvent.run_id == AgentRun.id,
        CANDIDATE_TYPE_PREDICATE,
        AgentEvent.body["cancel_epoch"].astext == cast(AgentRun.cancel_epoch, String),
    ]
    key_expr = AgentEvent.body["command"]["idempotency_key"].astext
    if known_keys is None:
        conditions.append(
            ~select(RequestKey.key)
            .where(
                RequestKey.tenant_id == AgentEvent.tenant_id,
                RequestKey.actor_id == ctx.actor_id,
                RequestKey.key == key_expr,
            )
            .exists()
        )
    elif known_keys:
        conditions.append(
            or_(key_expr.is_(None), key_expr != all_(literal(known_keys, ARRAY(String))))
        )
    return select(AgentEvent.id).where(*conditions).exists()


def _visible(session, ctx, run):
    """The same checks as reading the run itself; an unreadable run is left out.

    Returns what the run works on, for the card title (D797): thirty runs started from
    one prompt all read as that prompt, and only the proposal or project tells them apart.
    """
    subject = None
    if run.proposal_id is not None:
        from pdos_next.domain.categories.preproject.access import proposal

        row = proposal(session, ctx, run.proposal_id)
        subject = {"kind": "proposal", "id": str(row.id), "title": row.title}
    from pdos_next.agent.domain_bindings.project_scope import require_project

    project = require_project(session, ctx, run.project_id, run.product_id)
    if subject is None and project is not None and run.project_id is not None:
        subject = {"kind": "project", "id": str(project.id), "title": project.name}
    return subject


def _question_page(session, ctx, runs):
    """Runs already limited to RUN_LIMIT in one personal or category RR snapshot."""
    from pdos_next.agent.enterprise_search.assistant_answer import hidden_runs

    waiting = [run for run in runs if run.state == "waiting_input"]
    if not waiting:
        return {}, set(), set()
    checked = [run for run in waiting if run.error_code not in REVIEW_CODES]
    hidden = set()
    if checked:
        # Populate only the deferred source-proof versions on the selected identity-map rows.
        session.scalars(
            select(AgentRun)
            .options(load_only(AgentRun.id, AgentRun.versions))
            .where(
                AgentRun.tenant_id == ctx.tenant_id,
                AgentRun.id.in_([run.id for run in checked]),
            )
        ).all()
        try:
            hidden = hidden_runs(session, checked)
        except DomainError:
            # An exceptional proof must not suppress unrelated runs on this page.
            for run in checked:
                try:
                    hidden.update(hidden_runs(session, [run]))
                except DomainError:
                    hidden.add(run.id)
    ids = [run.id for run in waiting if run.id not in hidden]
    # As before batching: a run stopped for review (REVIEW_CODES) shows a review card, never
    # questions, even if its current turn is a needs_input event.
    review = {run.id for run in waiting if run.error_code in REVIEW_CODES}
    events, answered = {}, set()
    if ids:
        for event, input_id in wait_events(session, ctx.tenant_id, ids):
            if input_id is not None:
                answered.add(event.run_id)
            elif event.body["type"] == "needs_input" and event.run_id not in review:
                events[event.run_id] = event
    return events, answered, hidden


def _questions(event):
    raw = event.body.get("questions") if event else None
    if not isinstance(raw, list):
        return None, None
    questions = []
    for item in raw:
        if not isinstance(item, dict) or not isinstance(item.get("question"), str):
            continue
        questions.append(
            {
                "id": str(item.get("id", "")),
                "question": item["question"],
                "why": item.get("why") if isinstance(item.get("why"), str) else "",
                "options": [
                    {"value": str(option.get("value")), "label": str(option.get("label"))}
                    for option in item.get("options") or []
                    if isinstance(option, dict)
                ],
                "allow_free_text": item.get("allow_free_text") is not False,
            }
        )
    return questions or None, event.sequence


def _candidate(item):
    from pdos_next.core.command_handlers import tier_of

    operation = item.get("operation")
    tier = None
    if operation:
        try:
            tier = tier_of(operation)
        except DomainError:
            tier = None
    reason = None
    if item.get("kind") in SEPARATE_KINDS or not item.get("command"):
        reason = "separate_entry"
    elif tier not in PACKAGE_TIERS:
        reason = "named_decision"
    entry = {
        "event_id": item["event_id"],
        "sequence": item["sequence"],
        "operation": operation,
        "write_tier": tier,
        "kind": item.get("kind"),
        "package": reason is None,
        "separate_reason": reason,
        "command": item.get("command") if reason is None else None,
    }
    if isinstance(item.get("summary"), dict):
        entry["summary"] = item["summary"]
    return entry


def _candidate_events(session, ctx, runs):
    """Every listed run's candidate events in one statement, and their saved receipts in
    three: one round trip per run and three per candidate was most of this read (D796)."""
    from pdos_next.domain.categories.preproject.material_candidate_edits import (
        preload_saved_receipts,
    )

    by_run = {run.id: [] for run in runs}
    if not by_run:
        return by_run
    for row in session.scalars(
        select(AgentEvent)
        .where(
            AgentEvent.tenant_id == ctx.tenant_id,
            AgentEvent.run_id.in_(by_run),
            CANDIDATE_TYPE_PREDICATE,
        )
        .order_by(AgentEvent.run_id, AgentEvent.sequence)
    ):
        if len(by_run[row.run_id]) <= EVENT_LIMIT:
            by_run[row.run_id].append(row)
    identities = []
    artifact_ids = set()
    for rows in by_run.values():
        for row in rows:
            try:
                identities.append(UUID(row.body["candidate_id"]))
            except (KeyError, TypeError, ValueError):
                pass
            command = row.body.get("command")
            if isinstance(command, dict):
                for read in command.get("source_read_set") or ():
                    if isinstance(read, dict) and isinstance(read.get("artifact_id"), str):
                        try:
                            artifact_ids.add(UUID(read["artifact_id"]))
                        except ValueError:
                            pass
    if artifact_ids:
        # Warm both the pinned identity map and read_snapshot proof cache in one query
        # so source_for() avoids per-candidate Artifact reads.
        proof = request_proof(session)
        for artifact in session.scalars(
            select(Artifact).where(
                Artifact.tenant_id == ctx.tenant_id,
                Artifact.id.in_(artifact_ids),
            )
        ):
            proof.read_rows[(Artifact, artifact.id)] = artifact
    proposal_ids = {run.proposal_id for run in runs if run.proposal_id is not None}
    if proposal_ids and ctx.category_id is not None:
        session.scalars(
            select(Proposal).where(
                Proposal.tenant_id == ctx.tenant_id,
                Proposal.category_id == ctx.category_id,
                Proposal.id.in_(proposal_ids),
            )
        ).all()
    preload_saved_receipts(session, identities)
    return by_run


def _preload_projection(session, ctx, runs, by_run):
    """Batch-load PreparedCandidate, RequestKey, and Receipt once per category snapshot."""
    run_ids = [run.id for run in runs]
    if not run_ids:
        return {"candidates": {}, "keys": {}, "receipts": {}}
    candidate_ids = set()
    idempotency_keys = set()
    for rows in by_run.values():
        for row in rows[:EVENT_LIMIT]:
            try:
                candidate_ids.add(UUID(row.body["candidate_id"]))
            except (KeyError, TypeError, ValueError):
                pass
            command = row.body.get("command")
            if isinstance(command, dict) and isinstance(command.get("idempotency_key"), str):
                idempotency_keys.add(command["idempotency_key"])
    candidates = (
        {
            row.id: row
            for row in session.scalars(
                select(PreparedCandidate).where(
                    PreparedCandidate.tenant_id == ctx.tenant_id,
                    PreparedCandidate.run_id.in_(run_ids),
                    PreparedCandidate.id.in_(candidate_ids),
                )
            )
        }
        if candidate_ids
        else {}
    )
    keys = (
        {
            row.key: row
            for row in session.scalars(
                select(RequestKey).where(
                    RequestKey.tenant_id == ctx.tenant_id,
                    RequestKey.actor_id == ctx.actor_id,
                    RequestKey.key.in_(idempotency_keys),
                )
            )
        }
        if idempotency_keys
        else {}
    )
    receipt_ids = [key.receipt_id for key in keys.values()]
    receipts = (
        {
            row.id: row
            for row in session.scalars(
                select(Receipt).where(
                    Receipt.tenant_id == ctx.tenant_id,
                    Receipt.id.in_(receipt_ids),
                )
            )
        }
        if receipt_ids
        else {}
    )
    return {"candidates": candidates, "keys": keys, "receipts": receipts}


def _group(session, ctx, run, category, question, answered, events=None, *, preloaded=None):
    from pdos_next.agent.domain_bindings.domain_candidates import project_rows

    subject = _visible(session, ctx, run)
    candidates = []
    more = False
    if run.category_id is not None:
        if events is None:
            events = _candidate_events(session, ctx, [run])[run.id]
        more = len(events) > EVENT_LIMIT
        candidates = [
            _candidate(item)
            for item in project_rows(
                session, ctx, run, events[:EVENT_LIMIT], preloaded=preloaded
            )
            if item.get("state") == "pending"
        ]
    questions, question_sequence = _questions(question)
    waiting = run.state == "waiting_input" and not answered
    if not candidates and not waiting:
        return None
    return {
        "run_id": str(run.id),
        "goal": run.goal,
        "subject": subject,
        "status": run.state,
        "error_code": run.error_code,
        "reading_token": f"{run.state}:{run.cancel_epoch}",
        "created_at": run.created_at.isoformat(),
        "scope": "category" if run.category_id else "personal",
        "category": category,
        "product_id": str(run.product_id) if run.product_id else None,
        "proposal_id": str(run.proposal_id) if run.proposal_id else None,
        "project_id": str(run.project_id) if run.project_id else None,
        "questions": questions or [],
        "question_sequence": question_sequence,
        "needs_review": waiting and not questions,
        "candidates": candidates,
        "more_candidates": more,
    }


def _inbox_states(session, ctx):
    """The caller's latest inbox state per own run: what 忽略 here and 归档 in the inbox
    both write (D798). No new store and no new operation."""
    from pdos_next.domain.my_work.inbox.models import InboxState

    return {
        row.target_id: row
        for row in session.execute(
            select(
                InboxState.target_id,
                InboxState.revision,
                InboxState.archived,
                InboxState.read_through,
                InboxState.followed,
            )
            .where(
                InboxState.tenant_id == ctx.tenant_id,
                InboxState.owner_id == ctx.requester_id,
                InboxState.kind == "run",
            )
            .distinct(InboxState.target_id)
            .order_by(InboxState.target_id, InboxState.revision.desc())
        )
    }


def _set_aside(session, ctx, states, categories):
    """Runs the person set aside and that have not changed since, newest first.

    As in the inbox, the state names the run as it was then (`state:cancel_epoch`); once
    the run moves on it counts as waiting again.
    """
    archived = [identity for identity, row in states.items() if row.archived]
    if not archived:
        return []
    rows = session.execute(
        select(
            AgentRun.id, AgentRun.goal, AgentRun.state, AgentRun.cancel_epoch,
            AgentRun.created_at, AgentRun.category_id, AgentRun.proposal_id,
        )
        .where(*_mine(ctx), AgentRun.id.in_(archived))
        .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
    ).all()
    # Named like the cards (D797); only proposals this person can read now have a title.
    proposals = _heads(
        session, ctx, Proposal, {row.proposal_id for row in rows} - {None}, ("title",)
    )
    return [
        {
            "run_id": str(row.id),
            "goal": row.goal,
            "subject": {
                "kind": "proposal",
                "id": str(row.proposal_id),
                "title": proposals[row.proposal_id].title,
            }
            if row.proposal_id in proposals
            else None,
            "created_at": row.created_at.isoformat(),
            "category": categories.get(row.category_id),
            "reading_token": f"{row.state}:{row.cancel_epoch}",
            "inbox": {"revision": states[row.id].revision, "followed": states[row.id].followed},
        }
        for row in rows
        if states[row.id].read_through == f"{row.state}:{row.cancel_epoch}"
        # An unreadable category is never named, so its run is not listed either.
        and (row.category_id is None or row.category_id in categories)
    ]


def _fold(groups, as_of):
    """Mark what is folded away rather than counted (D798); returns the count that is not.

    Folded packages stay in the read with their candidates: this changes how many cards
    ask for attention, never what can be confirmed.
    """
    cutoff, newest, listed = as_of - timedelta(days=AGED_DAYS), {}, 0
    for group in groups:  # newest first
        waiting = group["status"] == "waiting_input"
        group["aged"] = not waiting and datetime.fromisoformat(group["created_at"]) < cutoff
        group["superseded_by"] = None
        subject = group.get("subject")
        if not group["aged"] and subject and subject["kind"] == "proposal":
            # Several runs on one proposal: the newest package leads, earlier ones fold
            # under it. A run still asking a question is never folded.
            if subject["id"] in newest and not waiting:
                group["superseded_by"] = newest[subject["id"]]
            else:
                newest.setdefault(subject["id"], group["run_id"])
        listed += not group["aged"] and group["superseded_by"] is None
    return listed


def _category_groups(engine, scoped, category, set_aside=(), before=None):
    """One category's runs in that category's own read snapshot.

    The last value is how far the read got when older runs are left, else None.
    """
    groups, unavailable, truncated = [], 0, False
    try:
        with _open(engine, scoped, scoped.category_id) as s:
            known_keys = list(
                s.scalars(
                    select(RequestKey.key).where(
                        RequestKey.tenant_id == scoped.tenant_id,
                        RequestKey.actor_id == scoped.actor_id,
                    )
                )
            )
            point = before
            # P290: a window whose cards were all replaced by later ones is read past, so the
            # runs behind it stay reachable; a longer stretch goes on from the next page.
            for _ in range(WINDOW_READS):
                runs = list(
                    s.scalars(
                        select(AgentRun)
                        .options(*_RUN_CARD)
                        .where(
                            *_mine(scoped),
                            AgentRun.category_id == scoped.category_id,
                            AgentRun.id.notin_(set_aside),
                            *((AgentRun.created_at < point,) if point is not None else ()),
                            or_(
                                (AgentRun.state == "waiting_input") & ~current_wait_answered(),
                                _undecided(scoped, known_keys),
                            ),
                        )
                        .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
                        .limit(RUN_LIMIT + 1)
                    )
                )
                truncated = len(runs) > RUN_LIMIT
                runs = runs[:RUN_LIMIT]
                point = runs[-1].created_at if runs else point
                events = _candidate_events(s, scoped, runs)
                preloaded = _preload_projection(s, scoped, runs, events)
                # P290 item 4: one query says which of these cards a later run prepared again.
                from pdos_next.agent.domain_bindings.superseding import newest

                preloaded["newest"] = newest(
                    s, scoped, [(event, run) for run in runs for event in events[run.id]]
                )
                questions, answered, hidden = _question_page(s, scoped, runs)
                unavailable += len(hidden)
                for run in runs:
                    if run.id in hidden:
                        continue
                    try:
                        group = _group(
                            s,
                            scoped,
                            run,
                            category,
                            questions.get(run.id),
                            run.id in answered,
                            events[run.id],
                            preloaded=preloaded,
                        )
                    except DomainError:
                        unavailable += 1
                        continue
                    if group:
                        groups.append(group)
                if groups or not truncated:
                    break
    except DomainError:
        return [], 0, None
    return groups, unavailable, point if truncated else None


def read(engine, ctx, before=None, *, category_workers=None):
    """Newest runs first; at most RUN_LIMIT runs, with `truncated` when more may exist.

    D426: `before` reads the next older page (runs created strictly before it); a truncated
    page says where to continue in `next_before`."""
    with _open(engine, ctx) as s:
        _personal(s, ctx)
        as_of = s.scalar(select(func.transaction_timestamp()))
        category_ids = set(
            s.scalars(select(AgentRun.category_id).where(*_mine(ctx)).distinct())
        ) - {None}
        # Plain values: the rows are read again inside each category's own snapshot.
        categories = {
            key: {"id": str(key), "name": row.name}
            for key, row in _heads(s, ctx, Category, category_ids, ("name",)).items()
        }
        states = _inbox_states(s, ctx)
        set_aside = _set_aside(s, ctx, states, categories)
        aside_ids = [UUID(item["run_id"]) for item in set_aside]
        personal = list(
            s.scalars(
                select(AgentRun)
                .options(*_RUN_CARD)
                .where(
                    *_mine(ctx),
                    AgentRun.category_id.is_(None),
                    AgentRun.state == "waiting_input",
                    ~current_wait_answered(),
                    AgentRun.id.notin_(aside_ids),
                    *((AgentRun.created_at < before,) if before is not None else ()),
                )
                .order_by(AgentRun.created_at.desc(), AgentRun.id.desc())
                .limit(RUN_LIMIT + 1)
            )
        )
        groups, unavailable = [], 0
        cut = len(personal) > RUN_LIMIT
        personal = personal[:RUN_LIMIT]
        floors = [personal[-1].created_at] if cut else []
        questions, answered, hidden = _question_page(s, ctx, personal)
        unavailable += len(hidden)
        for run in personal:
            if run.id in hidden:
                continue
            try:
                group = _group(s, ctx, run, None, questions.get(run.id), run.id in answered)
            except DomainError:
                unavailable += 1
                continue
            if group:
                groups.append(group)
    # Unreadable categories never appear: their runs are not counted or named.
    # Each category already has its own snapshot and session, so they are read side by
    # side; the wait is the database's, not this process's (D796).
    ordered = sorted(categories, key=str)
    workers = CATEGORY_WORKERS if category_workers is None else max(1, int(category_workers))
    if len(ordered) > 1 and workers > 1:
        with ThreadPoolExecutor(max_workers=min(workers, len(ordered))) as pool:
            # One copy of the caller's context per task: tracing and request state follow
            # the read, and a context cannot be entered by two threads at once.
            tasks = [
                pool.submit(
                    copy_context().run,
                    _category_groups,
                    engine,
                    replace(ctx, category_id=key),
                    categories[key],
                    aside_ids,
                    before,
                )
                for key in ordered
            ]
            parts = [task.result() for task in tasks]
    else:
        parts = [
            _category_groups(
                engine, replace(ctx, category_id=key), categories[key], aside_ids, before
            )
            for key in ordered
        ]
    for found, missing, floor in parts:
        groups.extend(found)
        unavailable += missing
        if floor is not None:
            floors.append(floor)
    groups.sort(key=lambda group: (group["created_at"], group["run_id"]), reverse=True)
    # Below the newest point where a read stopped, some runs are still unread: what is
    # already known from there on belongs to the next page, so nothing is skipped.
    next_before = max(floors).isoformat() if floors else None
    if floors:
        groups = [
            group
            for group in groups
            if datetime.fromisoformat(group["created_at"]) >= max(floors)
        ]
    if len(groups) > RUN_LIMIT:
        groups = groups[:RUN_LIMIT]
        next_before = groups[-1]["created_at"]
    for group in groups:
        state = states.get(UUID(group["run_id"]))
        group["inbox"] = {
            "revision": state.revision if state else 0,
            "followed": bool(state and state.followed),
        }
    listed = _fold(groups, as_of)
    return {
        "version": VERSION,
        "principal_id": str(ctx.requester_id),
        "as_of": as_of.isoformat(),
        "runs": groups,
        "total_runs": len(groups),
        # What asks for attention now: not set aside, not aged, not an earlier package.
        "listed_runs": listed,
        "set_aside_runs": set_aside[:SET_ASIDE_LIMIT],
        "set_aside_count": len(set_aside),
        "aged_days": AGED_DAYS,
        "candidate_count": sum(len(group["candidates"]) for group in groups),
        "question_count": sum(len(group["questions"]) for group in groups),
        "truncated": next_before is not None,
        "next_before": next_before,
        "unavailable_runs": unavailable,
    }

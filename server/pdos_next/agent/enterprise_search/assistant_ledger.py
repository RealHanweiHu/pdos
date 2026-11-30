"""Run-bound citations authored by actual completed search reads, never model JSON."""

from contextlib import contextmanager
from copy import deepcopy
from types import SimpleNamespace
from uuid import NAMESPACE_URL, UUID, uuid5

from sqlalchemy import select

from pdos_next.agent.domain_bindings.deterministic_proofs import (
    _historical_read,
    archived_citation_read,
    reconciled_epoch,
)
from pdos_next.agent.session.models import AgentToolCall
from pdos_next.core.service import digest
from pdos_next.errors import DomainError

ROOT_TOOLS = frozenset({"assistant.search", "assistant.materials.read"})
TOOLS = ROOT_TOOLS | {"assistant.extract", "assistant.citations.read", "assistant.compare"}
# Every tool whose completed calls carried() reads, for a page prefetch (D757),
# including D792 facades that dispatch to those tools.
FACADE_TOOLS = frozenset({"workspace.search", "workspace.inspect"})
LEDGER_TOOLS = TOOLS | {"conversation.history"} | FACADE_TOOLS
# The AgentRun columns the carried-source proofs read: the Run scope plus lineage,
# state, epoch, revert and versions. A page loads only these, never the answer body.
RUN_COLUMNS = (
    "id", "tenant_id", "requester_id", "writer_id", "session_id", "category_id",
    "product_id", "proposal_id", "project_id", "cancel_epoch", "private_context",
    "data_categories", "customer_identities", "trigger", "versions", "state", "reverted_at",
    "continued_from_id", "created_at",
)
_PASS = "assistant_ledger_guard_pass"


def deny(reason):
    raise DomainError(
        "FORBIDDEN_SCOPE",
        "引用须来自本次运行的实际读取账本。",
        403,
        detail={"reason_key": "assistant_" + reason},
    )


def citation_id(run_id, call_id, item):
    fixed = {key: value for key, value in item.items() if key != "citation_id"}
    return str(uuid5(NAMESPACE_URL, digest([str(run_id), str(call_id), fixed])))


def completed(session, scope, tools=TOOLS, *, archive=False):
    from pdos_next.agent.domain_bindings.primitive_facades import (
        FACADE_TARGETS,
        facade_tools_for,
        resolve_call_target,
        unwrap_facade_request,
    )

    queried = set(tools) | facade_tools_for(tools)
    page = page_memo(session)
    if page is not None and scope.run_id in page["calls"] and queried <= LEDGER_TOOLS:
        # The same rows the query below returns, read for the whole page at once.
        calls = [call for call in page["calls"][scope.run_id]
                 if call.tenant_id == scope.tenant_id and call.tool in queried]
    else:
        calls = session.scalars(
            select(AgentToolCall)
            .where(
                AgentToolCall.tenant_id == scope.tenant_id,
                AgentToolCall.run_id == scope.run_id,
                AgentToolCall.tool.in_(queried),
                AgentToolCall.state == "completed",
            )
            .order_by(AgentToolCall.created_at, AgentToolCall.id)
        ).all()
    result = []
    for call in calls:
        if archive:
            # One facade can also list categories or read memory. Such reads carry
            # no citation metadata and cannot supply an archived citation proof.
            if call.tool in FACADE_TARGETS and resolve_call_target(session, call)[0] not in tools:
                continue
            _run, actual, binding, arguments = archived_citation_read(
                session, scope, call.id, deny=deny
            )
        else:
            _run, actual, binding, arguments = _historical_read(
                session, scope, call.id, "ordinary/v1", deny=deny
            )
        canon_tool, canon_args = actual.tool, arguments
        if actual.tool in FACADE_TARGETS:
            try:
                canon_tool, canon_args = unwrap_facade_request(actual.tool, arguments)
            except DomainError:
                deny("isolation_invalid")
            if canon_tool not in tools:
                continue
        if binding.isolation != "main" or canon_tool not in tools:
            deny("isolation_invalid")
        result.append(
            (
                SimpleNamespace(id=actual.id, tool=canon_tool, result=deepcopy(actual.result)),
                deepcopy(canon_args),
            )
        )
    return result


@contextmanager
def one_pass(session):
    """Prove each earlier Run's sealed search reads once per guard pass (D268).

    A pass walks the lineage of the current Run and of every earlier round, so the
    same ancestor used to be proven once per later round: O(rounds²) per guard. The
    memo lives in this one transaction only; the next pass proves everything again
    against current state, and callers always get their own copy.

    Scope: the memo is a value in ``session.info`` of this one ORM session, created
    when the outermost pass opens and removed when it closes. It is never module
    level and never reused across transactions, requests, sessions or tenants; do not
    move it anywhere longer lived, because every check in it is a current-state check.
    """
    info = getattr(session, "info", None)
    if not isinstance(info, dict) or _PASS in info:
        yield  # Not an ORM session (no memo), or an outer pass already holds one.
        return
    info[_PASS] = {"search": {}, "runs": {}}
    try:
        yield
    finally:
        info.pop(_PASS, None)


def pass_memo(session, part):
    """This pass's memo for ``part`` ("search" or "runs"), or None outside a pass."""
    info = getattr(session, "info", None)
    memo = info.get(_PASS) if isinstance(info, dict) else None
    return None if memo is None else memo[part]


def page_memo(session):
    """The open page cache (D757), or None: then every lookup queries as before."""
    info = getattr(session, "info", None)
    memo = info.get(_PASS) if isinstance(info, dict) else None
    return None if memo is None else memo.get("page")


@contextmanager
def page_pass(session, runs):
    """One page check's cache (D757), inside a D268 pass.

    Scope: created when one ``readable_runs`` call starts and discarded when it
    returns, in the caller's one transaction and read snapshot. Never module level and
    never reused across calls, requests, sessions or tenants; an outer pass gets back
    exactly the memo it had. Every lookup that uses it falls back to its own query for
    anything the page did not read, so a missing or partial cache changes no result.
    """
    with one_pass(session):
        info = getattr(session, "info", None)
        memo = info.get(_PASS) if isinstance(info, dict) else None
        if memo is None:
            yield
            return
        previous = memo.get("page")
        memo["page"] = {"runs": {}, "search": {}, "covered": set(), "sessions": set(),
                        "calls": {},
                        "work_states": {}, "issued": {}, "registry": {}, "authority": {},
                        "lineage": None, "bindings": None, "reconciled": None, "held": []}
        try:
            prefetch(session, list(runs))
            yield
        finally:
            if previous is None:
                memo.pop("page", None)
            else:
                memo["page"] = previous


def prefetch(session, runs):
    """Read once what a page of runs' carried-source proofs look up (D757).

    Only inside ``page_pass``, in the caller's own read snapshot and ordinary RLS. The
    rows are exactly those the per-run queries would return; every proof still runs
    its own checks on them, and a lookup outside what was read here queries as before.
    Rows are held for the page, so lookups by key hit the identity map.
    """
    from sqlalchemy import and_, or_, tuple_
    from sqlalchemy.orm import load_only

    from pdos_next.agent.session.models import AgentRun, AgentSession
    from pdos_next.agent.session.work_state_models import AgentWorkState
    from pdos_next.core.models import Category, Principal, Product

    page = page_memo(session)
    if page is None or not runs:
        return
    tenant = runs[0].tenant_id
    ids = {run.id for run in runs}
    tree = select(AgentRun.id, AgentRun.continued_from_id).where(
        AgentRun.id.in_(ids)
    ).cte("page_lineage", recursive=True)
    tree = tree.union(select(AgentRun.id, AgentRun.continued_from_id).join(
        tree, AgentRun.id == tree.c.continued_from_id
    ))
    columns = [getattr(AgentRun, name) for name in RUN_COLUMNS]
    ancestors = session.scalars(select(AgentRun).options(load_only(*columns)).where(
        AgentRun.id.in_(select(tree.c.id)), AgentRun.id.not_in(ids),
    )).all() if any(run.continued_from_id for run in runs) else []
    rows = list(runs) + list(ancestors)
    page["runs"].update((row.id, row) for row in rows)
    page["covered"].update(row.id for row in rows)
    page["sessions"].update((row.tenant_id, row.session_id) for row in rows)
    everyone = [row.id for row in rows]
    calls = session.scalars(select(AgentToolCall).where(
        AgentToolCall.tenant_id == tenant, AgentToolCall.run_id.in_(everyone),
        or_(and_(AgentToolCall.tool.in_(LEDGER_TOOLS), AgentToolCall.state == "completed"),
            AgentToolCall.tool == "model"),
    )).all()
    by_run = {identity: [] for identity in everyone}
    for call in calls:
        if call.tool in LEDGER_TOOLS and call.state == "completed":
            by_run[call.run_id].append(call)
    for values in by_run.values():
        values.sort(key=lambda call: (call.created_at, call.id))
    page["calls"].update(by_run)
    pairs = set()
    for row in rows:
        revision = ((row.versions or {}).get("work_state") or {}).get("revision")
        if type(revision) is int and revision:
            pairs.add((row.session_id, revision))
    states = session.scalars(select(AgentWorkState).where(
        tuple_(AgentWorkState.session_id, AgentWorkState.revision).in_(list(pairs))
    )).all() if pairs else []
    page["work_states"].update((pair, None) for pair in pairs)
    for state in states:
        page["work_states"][(state.session_id, state.revision)] = state
    people = {person for row in rows for person in (row.requester_id, row.writer_id)}
    held = [*ancestors, *calls, *states]
    held += session.scalars(select(Principal).where(Principal.id.in_(people))).all()
    held += session.scalars(select(AgentSession).where(
        AgentSession.id.in_({row.session_id for row in rows})
    )).all()
    categories = {row.category_id for row in rows if row.category_id}
    if categories:
        held += session.scalars(select(Category).where(Category.id.in_(categories))).all()
    products = {row.product_id for row in rows if row.product_id}
    if products:
        held += session.scalars(select(Product).where(Product.id.in_(products))).all()
    projects = {row.project_id for row in rows if row.project_id}
    if projects:
        from pdos_next.domain.projects.models import Project

        held += session.scalars(select(Project).where(Project.id.in_(projects))).all()
    page["held"].extend(held)


def search_issued(session, scope, *, archive=False):
    outer = pass_memo(session, "search") if archive else None
    page = page_memo(session) if archive else None
    # Inside a page check (D757) new entries go to the page cache and end with it.
    memo = page["search"] if page is not None else outer
    for known in (outer, memo):
        if known is not None and scope in known:
            return deepcopy(known[scope])
    result = {}
    for call, _arguments in completed(session, scope, ROOT_TOOLS, archive=archive):
        for item in call.result.get("items", []):
            if not isinstance(item, dict) or item.get("citation_id") != citation_id(
                scope.run_id, call.id, item
            ):
                deny("citation_invalid")
            identity = str(UUID(item["citation_id"]))
            result[identity] = deepcopy(item)
    if memo is not None:
        memo[scope] = deepcopy(result)
    return result


def issued(session, scope, *, archive=False):
    page = page_memo(session)
    if page is None:
        return _issued(session, scope, archive=archive)
    # A page proves each run's issued citations once, whichever later round cites it.
    key = (scope, archive)
    if key not in page["issued"]:
        page["issued"][key] = _issued(session, scope, archive=archive)
    return deepcopy(page["issued"][key])


def _issued(session, scope, *, archive=False):
    from pdos_next.agent.session.models import AgentRun

    from .assistant_inheritance import expand

    result = search_issued(session, scope, archive=archive)
    run = session.get(AgentRun, scope.run_id)
    if run is None:
        deny("run_unreadable")
    frozen = run.versions.get("work_state", {})
    refs = list(frozen.get("citations", []))
    if refs and digest(frozen) != run.versions.get("work_state_digest"):
        deny("work_state_changed")
    for call, _args in completed(session, scope, {"assistant.citations.read"}, archive=archive):
        refs.extend(call.result["items"])
    if refs:
        result.update(expand(session, run, refs))
    from pdos_next.agent.session.context_corrections import accepts, frozen_condition

    condition = frozen_condition(run)
    return {cid: item for cid, item in result.items() if accepts(item, condition)}


def select_issued(session, scope, identities):
    actual = issued(session, scope)
    selected = {str(identity): actual.get(str(identity)) for identity in identities}
    if any(value is None for value in selected.values()):
        deny("citation_not_issued")
    return selected


def carried(session, scope):
    with one_pass(session):
        return _carried(session, scope)


def _carried(session, scope):
    from pdos_next.agent.domain_bindings.execution import scope_for_run
    from pdos_next.agent.session.models import AgentRun
    from pdos_next.agent.session.work_state_models import AgentWorkState

    run = session.get(AgentRun, scope.run_id)
    if run is None:
        deny("run_unreadable")
    interrupted = run.state in {"failed", "cancelled"} or (
        reconciled_epoch(session, run, deny=deny) is not None
    )
    own = issued(session, scope, archive=interrupted)
    origins = set()
    frozen = run.versions.get("conversation_memory", {})
    pages = [frozen]
    # Page descriptors freeze cursors and digests, not the returned history. Use
    # the immutable, execution-bound read result that actually entered context.
    pages.extend(call.result for call, _args in completed(
        session, scope, {"conversation.history"}, archive=interrupted
    ))
    for page in pages:
        if page.get("session_id") not in (None, str(run.session_id)):
            continue  # Another Session's page (P85) is a dated memory record only.
        origins.update(
            UUID(turn["run_id"])
            for turn in page.get("turns", [])
            if turn.get("historical_outcome") is not None
        )
    state = run.versions.get("work_state", {})
    if state.get("revision"):
        page = page_memo(session)
        pair = (run.session_id, state["revision"])
        if page is not None and pair in page["work_states"]:
            stored = page["work_states"][pair]  # (tenant, session, revision) is unique.
        else:
            stored = session.scalar(
                select(AgentWorkState).where(
                    AgentWorkState.session_id == run.session_id,
                    AgentWorkState.revision == state["revision"],
                )
            )
        if state.get("unfinished") or state.get("questions"):
            if stored is None:
                deny("work_state_unreadable")
            origins.add(UUID(stored.body["current_goal"]["run_id"]))
    historical = {}
    # Earlier rounds whose rows this pass already read under ordinary RLS are not
    # fetched again (D268); the same session and requester filters still apply.
    memo = pass_memo(session, "runs")
    page = page_memo(session)
    # Inside a page check (D757) rows live in the page cache, read under the same RLS,
    # and end with it; the session and requester filters below still apply.
    store = page["runs"] if page is not None else memo
    known = {**(memo or {}), **store} if page is not None else (memo if memo is not None else {})
    reused = [known[identity] for identity in origins if identity in known]
    wanted = [identity for identity in origins if identity not in known]
    fetched = (
        session.scalars(
            select(AgentRun).where(
                AgentRun.id.in_(wanted),
                AgentRun.session_id == run.session_id,
                AgentRun.requester_id == run.requester_id,
            )
        ).all()
        if wanted
        else []
    )
    if store is not None:
        store.update((row.id, row) for row in fetched)
    rows = fetched + [row for row in reused
                      if row.session_id == run.session_id and row.requester_id == run.requester_id]
    if {row.id for row in rows} != origins:
        deny("history_unreadable")
    for origin in rows:
        historical.update(issued(session, scope_for_run(origin), archive=True))
    # Reissued refs are new IDs for historical, fixed reads. A later source
    # update must not invalidate their frozen metadata; extraction still requires
    # the exact original body. Revocation/withdrawal/scan checks remain current.
    inherited = {cid for cid, item in own.items() if "origin_run_id" in item}
    from pdos_next.agent.session.context_corrections import frozen_condition

    if frozen_condition(run):
        # Historical conversation prose is still a dated record. A new answer
        # may cite only own/currently reissued reads approved for this Run.
        return own, inherited
    return {**historical, **own}, (set(historical) - set(own)) | inherited

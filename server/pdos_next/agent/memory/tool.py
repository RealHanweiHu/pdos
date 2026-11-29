"""Read-tool adapter for memory.search; the person and range come from the Run."""

from sqlalchemy import exists, select

from pdos_next.agent.kernel.tool_arguments import tool_arguments
from pdos_next.core.service import digest

from .recall import MemorySearchInput, search, unavailable


def _started_call(session, run, arguments):
    """The single started memory.search (or facade workspace.search) call for these arguments."""
    from pdos_next.agent.domain_bindings.primitive_facades import resolve_call_target
    from pdos_next.agent.session.models import AgentToolCall
    from pdos_next.errors import DomainError

    rows = session.scalars(select(AgentToolCall).where(
        AgentToolCall.run_id == run.id,
        AgentToolCall.tool.in_(("memory.search", "workspace.search")),
        AgentToolCall.state == "started",
    )).all()
    matched = []
    expected_digest = digest(["memory.search", arguments])
    for call in rows:
        if call.tool == "memory.search":
            if call.input_digest == expected_digest:
                matched.append(call.id)
        else:
            try:
                target_name, target_args = resolve_call_target(session, call)
            except DomainError:
                continue
            if (
                target_name == "memory.search"
                and digest(["memory.search", target_args]) == expected_digest
            ):
                matched.append(call.id)
    return matched[0] if len(matched) == 1 else None


MEMORY_SNAPSHOT = "memory_query_profile"


def semantic_query(store, embedder, scope, arguments):
    """Query vector for the owner's episode vectors, run-accounted (P30, P85 第 3 项).

    None when “本人会话记录” is not selected: then nothing goes out. Otherwise the
    status says why recall stays keyword-only, never a silent empty result. The
    space is the owner's serving version (``vectors.serving``), frozen at the
    Run's first memory.search, so one Run never mixes two vector spaces.
    """
    from .models import MemoryEpisodeVector
    from .vectors import active_versions, coverage, serving

    with store.transaction(scope, lock=True) as (session, run):
        if unavailable(run, session) is not None:
            return None
        chosen = serving(session, run.requester_id)
        if chosen is None:
            return None
        if embedder is None or scope.isolation != "main":
            return {"status": "query_port_unavailable"}
        snapshot = embedder.frozen_profile(session, scope, run)
        if snapshot is None:
            return {"status": "query_profile_unavailable"}
        current = {version.id: version for version in active_versions(session)}
        version = current.get(snapshot.profile_version_id)
        if version is None:
            # The space this Run started with was disabled or superseded meanwhile.
            return {"status": "query_profile_mismatch"}
        if not session.scalar(select(exists().where(
                MemoryEpisodeVector.owner_id == run.requester_id,
                MemoryEpisodeVector.profile_version_id == version.id))):
            return {"status": "not_indexed_yet"}
        state = (chosen if chosen["profile_version_id"] == version.id
                 else coverage(session, run.requester_id, version))
        call_id = _started_call(session, run, arguments)
    if call_id is None:
        return {"status": "query_unavailable"}
    result = embedder.prepare(scope, call_id, arguments)
    if result.status != "ready" or result.vector is None:
        return {"status": result.status}
    return {"status": "ready", "vector": result.vector,
            "profile_version_id": snapshot.profile_version_id,
            "coverage": state["coverage"], "vector_pending": state["backlog"],
            "switching": chosen["switching"]}


def memory_search(store, query_embedding=None):
    def handler(scope, arguments):
        payload = tool_arguments(MemorySearchInput, arguments)
        embedder = query_embedding() if callable(query_embedding) else query_embedding
        semantic = (semantic_query(store, embedder, scope, arguments)
                    if "episode" in payload.kinds else None)
        with store.transaction(scope, lock=True) as (session, run):
            from .mode import turn_notice

            return turn_notice(run, search(session, run, payload, semantic=semantic))

    return handler

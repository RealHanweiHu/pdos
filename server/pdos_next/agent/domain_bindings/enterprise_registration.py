"""Register enterprise agent bindings."""

from dataclasses import replace


def register_agent_bindings(registrar):
    owner, adapters = registrar.owner, registrar.adapters
    from pdos_next.agent.enterprise_search.assistant_adapter import AssistantReadAdapter

    assistant_adapter = AssistantReadAdapter(owner.store, owner.commands)
    if owner.ports.embedding_query is not None:
        from pdos_next.agent.enterprise_search.embedding_query import QueryEmbedding

        assistant_adapter.query_embedding = QueryEmbedding(
            owner.store,
            owner.ports.embedding_query,
            source_guard=assistant_adapter.guard,
        )
    else:
        assistant_adapter.query_embedding = owner.enterprise_query_embedding(assistant_adapter)
    assistant_adapter.reranker = owner.ports.reranker
    owner._assistant_adapter = assistant_adapter

    def guard_action(scope, tool):
        # P222: private work read into a non-private personal run stays in its reply.
        from .personal_work_reads import guard_private_read

        guard_private_read(owner.store, scope, tool)
        assistant_adapter.guard_action(scope, tool)

    adapters = replace(
        adapters,
        citation_guard=assistant_adapter.guard,
        source_action_guard=guard_action,
    )
    adapters.read_tools["conversation.history"] = owner.conversation_history
    from pdos_next.agent.memory.tool import memory_search

    adapters.read_tools["memory.search"] = memory_search(
        owner.store,
        query_embedding=owner.memory_query_embedding(assistant_adapter),
    )
    from pdos_next.agent.subtasks.assistant_compare_profile import AssistantCompareProfile
    from pdos_next.agent.subtasks.assistant_extract_profile import AssistantExtractProfile

    from .host import BoundHost

    assistant_adapter.graph = AssistantExtractProfile(
        BoundHost(owner.store, adapters),
        assistant_adapter,
    )
    assistant_adapter.comparison_graph = AssistantCompareProfile(
        BoundHost(owner.store, adapters),
        assistant_adapter,
    )
    adapters.read_tools.update(assistant_adapter.handlers())
    adapters.read_resumes.update(assistant_adapter.resumes())
    adapters.read_restores.update(assistant_adapter.restores())
    for name, restore in assistant_adapter.restores().items():
        owner._history_readers[name] = lambda bound, args, previous, _consumer, callback=restore: (
            callback(bound, args, previous)
        )
    registrar.adapters = adapters

"""Deterministic orchestration for optional episode vectors; no source imports."""

from temporalio import workflow

from pdos_next.agent.enterprise_search.embedding_workflow import project


@workflow.defn
class MemoryEpisodeVectors:
    @workflow.run
    async def run(self, reference: dict):
        return await project("memory-embedding", "embed_memory_episodes", reference)

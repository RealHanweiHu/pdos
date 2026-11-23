"""Private material shares the worker's durable object volume with the run's originals."""

import os
from pathlib import Path

from pdos_next.agent.subtasks.research_adapter import ResearchArtifacts


def material_store(bootstrap):
    existing = bootstrap.ports.research_artifacts or bootstrap.ports.mcp_artifacts
    if existing is not None:
        return existing
    root = os.environ.get("PDOS_OBJECT_ROOT")
    if root:
        return ResearchArtifacts(Path(root) / "agent-subtasks", current=bootstrap.store.current)
    return None

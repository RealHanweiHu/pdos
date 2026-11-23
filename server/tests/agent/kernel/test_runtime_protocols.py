"""Cases that require a new resolution kind or a child with no remaining model turns."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest

from pdos_next.agent.kernel.bindings import VerifiedResolution
from pdos_next.agent.kernel.graph import AgentKernel
from pdos_next.agent.kernel.registry import ToolRegistry
from pdos_next.agent.subtasks.plugin_graph import choose
from pdos_next.agent.subtasks.profiles import ProfilePaused
from pdos_next.agent.subtasks.runtime import ProfileBatch
from pdos_next.errors import DomainError
from tests.agent.kernel.test_graph import Host, scope


def test_unrelated_resolution_uses_its_own_reference_and_keeps_other_waits():
    kind = "review_completed"
    witness = VerifiedResolution(kind, str(uuid4()), {"review_number": 42})
    verifier = SimpleNamespace(
        result_state="reviewed",
        matches=lambda bound, reference, proof: reference == proof.receipt_envelope,
    )
    hook = SimpleNamespace(resolution=lambda *_: (witness.envelope(), witness))
    kernel = AgentKernel(Host([]), ToolRegistry(resolution_verifiers={kind: verifier}))
    remaining = {"kind": kind, "tool": "review.prepare", "reference": {"review_number": 41}}
    pending = [remaining, {**remaining, "reference": {"review_number": 42}}]
    update = kernel.nodes(scope(), hooks=hook)["await_resolution"](
        {
            "pending_resolutions": pending,
            "messages": [],
            "tool_results": [],
        }
    )
    assert update["pending_resolutions"] == [remaining]
    assert update["consumed_input_refs"] == [witness.input_ref]
    assert update["tool_results"][0]["value"] == {"state": "reviewed", **witness.envelope()}


def test_cached_external_reply_rechecks_its_structured_digest_before_settlement():
    parent = SimpleNamespace(
        catalog=None, adapters=SimpleNamespace(subtask_artifacts=None, tool_registry=None)
    )
    result = {"rows": [{"quote": "verified"}]}
    restoring = ProfileBatch(parent, uuid4(), seals={"external_request": "fixed"})
    assert (
        asyncio.run(choose({"work": {"profiles": {}, "seals": restoring.seals}}))
        == "prepare_context"
    )
    with pytest.raises(ProfilePaused):
        restoring.settlement(result)
    assert asyncio.run(choose({"work": {"profiles": {}, "seals": restoring.seals}})) == "settle"
    settling = ProfileBatch(parent, restoring.call_id, seals=restoring.seals, node="settle")
    settling.settlement(result)
    with pytest.raises(DomainError, match="来源已变化"):
        settling.settlement({"rows": []})


def test_structured_read_preserves_first_observation_time_and_rechecks_facts():
    from pdos_next.agent.subtasks.profiles import drive_profiles, source_read_time

    parent = SimpleNamespace(adapters=SimpleNamespace(subtask_artifacts=None, tool_registry=None),
                             catalog=None)
    admitting = ProfileBatch(parent, None)
    with drive_profiles(admitting):
        first = source_read_time("2026-11-22T10:00:00+00:00")
        with pytest.raises(ProfilePaused):
            admitting.settlement({"value": 78, "as_of": first})
    settling = ProfileBatch(parent, uuid4(), seals=admitting.seals, node="settle")
    with drive_profiles(settling):
        later = source_read_time("2026-11-22T10:01:00+00:00")
        assert later == first
        settling.settlement({"value": 78, "as_of": later})
        with pytest.raises(DomainError, match="来源已变化"):
            settling.settlement({"value": 82, "as_of": later})


def test_duplicate_temporal_child_can_only_collect_the_existing_claim(monkeypatch):
    from temporalio.common import WorkflowIDReusePolicy
    from temporalio.exceptions import WorkflowAlreadyStartedError

    from pdos_next.agent.kernel import plugin_graph

    async def already_started(_run, *, args, id, id_reuse_policy, parent_close_policy):
        assert id_reuse_policy == WorkflowIDReusePolicy.REJECT_DUPLICATE
        assert parent_close_policy == plugin_graph.workflow.ParentClosePolicy.REQUEST_CANCEL
        raise WorkflowAlreadyStartedError(id, "SubtaskGraphWork")

    monkeypatch.setattr(plugin_graph.workflow, "execute_child_workflow", already_started)
    reference = {"call_id": str(uuid4()), "execution_key": "one", "tool_call_id": "read"}
    update = asyncio.run(
        plugin_graph.dispatch_subtasks(
            {
                "run_id": str(uuid4()),
                "cancel_epoch": 0,
                "pending_subtasks": [{**reference, "profiles": {}}],
            },
            SimpleNamespace(context={}),
        )
    )
    assert update == {"pending_subtasks": [reference]}


def test_registered_scope_echo_validates_an_additional_server_selector():
    from pdos_next.agent.kernel.registry import ToolSpec

    spec = ToolSpec(
        "fixture.read",
        "read",
        {},
        {},
        "read",
        "READ",
        allowed_scope_echo_fields=frozenset({"project_id"}),
    )
    registry = ToolRegistry([spec])
    bound = scope(project_id=uuid4())
    assert (
        registry.authorize(bound, spec.name, {"project_id": str(bound.project_id)}, {}, None)
        == spec
    )
    with pytest.raises(DomainError, match="绑定范围"):
        registry.authorize(bound, spec.name, {"project_id": str(uuid4())}, {}, None)

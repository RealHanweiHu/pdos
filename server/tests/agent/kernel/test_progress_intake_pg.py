"""P149 progress intake end to end on PostgreSQL: a routed fact is a candidate until the person
confirms it, its citation must come from this run's extraction, and a cancelled run's
candidate cannot be replayed. No model, network or provider is used."""

from copy import deepcopy
from datetime import UTC, datetime
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from projects.external_wait_pg.test_workflow import create_record
from projects.work_pg import test_workflow as flow
from projects.work_pg.test_workflow import original_security_work  # noqa: F401
from projects.work_pg.test_workflow import work as work  # noqa: F401
from sqlalchemy import select

from pdos_next.agent.domain_bindings import domain_candidates
from pdos_next.agent.domain_bindings import intake_candidates as intake
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.bindings import execution_key
from pdos_next.agent.kernel.skills import RowSchemaDeclaration
from pdos_next.agent.session.models import AgentEvent, AgentRun
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.agent.subtasks.extract_schemas import ExtractInput
from pdos_next.agent.subtasks.extract_service import ExtractionService
from pdos_next.core.database import tenant_session
from pdos_next.core.models import Receipt
from pdos_next.core.safety import verify_test_target
from pdos_next.core.service import Context
from pdos_next.domain.projects.external_wait.models import (
    ExternalWaitCurrent,
    ExternalWaitVersion,
)
from pdos_next.errors import DomainError
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for

OPERATION = "work.external_wait.record"
SOURCE = "Synthetic exact source"  # The fixture's registered native text, line 1


def intake_run(work, *, groups=("wait",)):
    setup = work.setup
    # The fixture registers a category-level native text source and binds it to the run.
    f = fixture(setup, project_id=work.project_id, skill_key=intake.SKILL, tool_groups=groups)
    f.store = KernelStore(setup.engine)
    f.artifact = f.arguments["artifact_id"]
    with tenant_session(setup.admin, setup.tenant, actor_id=setup.human,
                        requester_id=setup.human, category_id=setup.category) as session:
        run = session.get(AgentRun, f.scope.run_id)
        run.trigger = "conversation"
    return f


def extracted(f, *, line=1, quote=None):
    """A settled progress_fact extraction for this run, as the host records one."""
    quote = quote or "exact source"
    identity, _ = f.store.claim(
        f.scope, "extract:" + str(uuid4()), "evidence.extract", {"fixture": True},
    )
    f.store.settle(f.scope, identity, result={
        "row_schema": intake.ROW_SCHEMA,
        "proposal_id": "None",
        "project_id": str(f.scope.project_id),
        "rows": [{
            "artifact_id": f.artifact, "revision": 1, "locator": f"line:{line}",
            "quote": quote,
            "fields": {"kind": "external_wait", "assertion": "claimed",
                       "statement": "等外部回复图纸证据"},
        }],
        "rejected": [], "coverage": [], "failures": [],
    })
    return identity


def routed(work, f, *, line=1, title="Synthetic supplier drawing response"):
    arguments = {
        "project_id": str(work.project_id),
        "wait": None,
        "sources": [{"id": f.artifact, "revision": 1, "position": f"line:{line}"}],
        "reason": "原文说在等供方回图纸证据",
        "record": {**create_record(), "title": title},
    }
    source = model_for(f, OPERATION, arguments)
    bootstrap = Bootstrap(work.setup.engine)
    bootstrap.route = lambda *_: f.route
    key = execution_key(f.scope.run_id, source.model_call_id, 0)
    return bootstrap, arguments, key


def feed(work, f):
    setup = work.setup
    ctx = Context(setup.tenant, setup.human, setup.human, category_id=setup.category)
    with flow.scoped(work) as session:
        run = session.get(AgentRun, f.scope.run_id)
        return domain_candidates.read(session, ctx, run)["items"]


def test_routed_fact_is_a_candidate_until_the_person_confirms_it(work):
    verify_test_target(work.setup.admin)
    f = intake_run(work)
    extracted(f)
    bootstrap, arguments, key = routed(work, f)
    spec = f.registry.get(OPERATION)
    candidate = bootstrap.prepare_candidate(f.scope, spec, deepcopy(arguments), key)
    assert candidate["requires_human"] is True and candidate["state"] == "candidate"
    command = candidate["command"]
    line = SOURCE
    assert command["payload"]["sources"][0]["position"] == (
        f"line:1;quote_sha256:{sha256(line.encode()).hexdigest()}"
    )
    with flow.scoped(work) as session:
        assert session.scalar(select(ExternalWaitVersion).where(
            ExternalWaitVersion.project_id == work.project_id,
        )) is None, "Preparing a candidate writes no business fact"
    # The same model call replays the same candidate instead of a second one.
    again = bootstrap.prepare_candidate(f.scope, spec, deepcopy(arguments), key)
    assert again["event_id"] == candidate["event_id"]

    [item] = [row for row in feed(work, f) if row["event_id"] == candidate["event_id"]]
    assert item["kind"] == intake.KIND and item["state"] == "pending"
    assert item["facts"][0]["assertion"] == "claimed"

    changed = deepcopy(command)
    changed["payload"]["record"]["title"] = "A title the model never proposed"
    refused = flow.send(work, changed)
    assert refused.status_code == 403, refused.text
    assert "intake_command_changed" in refused.text

    response = flow.send(work, command)
    assert response.status_code == 200, response.text
    receipt = response.json()
    with flow.scoped(work) as session:
        saved = session.get(Receipt, UUID(receipt["id"]))
        assert saved.actor_id == work.setup.human and saved.command_id == UUID(
            command["command_id"]
        )
    [item] = [row for row in feed(work, f) if row["event_id"] == candidate["event_id"]]
    assert item["state"] == "adopted" and item["receipt"]["id"] == receipt["id"]


def test_citation_outside_the_extraction_and_cancelled_runs_are_refused(work):
    verify_test_target(work.setup.admin)
    f = intake_run(work)
    spec = f.registry.get(OPERATION)
    bootstrap, arguments, key = routed(work, f)
    with pytest.raises(DomainError) as missing:
        bootstrap.prepare_candidate(f.scope, spec, deepcopy(arguments), key)
    assert missing.value.detail["reason_key"] == "intake_extraction_missing"

    extracted(f)
    bootstrap, arguments, key = routed(work, f, line=2)
    with pytest.raises(DomainError) as outside:
        bootstrap.prepare_candidate(f.scope, spec, deepcopy(arguments), key)
    assert outside.value.detail["reason_key"] == "intake_citation_not_extracted"

    bootstrap, arguments, key = routed(work, f, title="Cancelled synthetic wait")
    candidate = bootstrap.prepare_candidate(f.scope, spec, deepcopy(arguments), key)
    with tenant_session(work.setup.admin, work.setup.tenant, actor_id=work.setup.human,
                        requester_id=work.setup.human, category_id=work.setup.category) as s:
        run = s.get(AgentRun, f.scope.run_id)
        run.state = "cancelled"
    [item] = [row for row in feed(work, f) if row["event_id"] == candidate["event_id"]]
    assert item["state"] == "cancelled" and item["command"] is None
    replay = flow.send(work, candidate["command"])
    assert replay.status_code in {409, 422}, replay.text
    assert replay.json()["code"] == "CANCELLED_RUN"
    with flow.scoped(work) as session:
        assert session.get(AgentEvent, UUID(candidate["event_id"])) is not None
        assert session.scalar(select(ExternalWaitVersion).where(
            ExternalWaitVersion.project_id == work.project_id,
        )) is None


def test_project_run_extracts_only_with_a_project_skill(work):
    verify_test_target(work.setup.admin)
    setup = work.setup
    f = intake_run(work)
    service = ExtractionService(f.store, f.adapter, f.catalog)
    payload = ExtractInput(row_schema=RowSchemaDeclaration(kind="progress_fact", version="1"),
                           artifact_version_ids=[UUID(f.artifact)])
    ctx = f.adapter.context(f.scope)
    with f.store.transaction(f.scope) as (session, run):
        binding = service._bind(session, ctx, f.scope, run, payload)
        assert binding.proposal_id is None and binding.project_id == work.project_id
        assert list(binding.seals) == [UUID(f.artifact)]
        package = f.catalog.configuration("progress_intake")
        assert (binding.task.skill_version, binding.task.skill_digest) == (
            package.version, package.digest,
        )
        child_text = binding.task.skill_content
        assert child_text and package.content.endswith(child_text)
        assert "只读分配原件" in child_text and "progress_intake/supply" not in child_text
    rfq = fixture(setup, project_id=work.project_id, skill_key="rfq_extraction")
    rfq_payload = ExtractInput(
        row_schema=RowSchemaDeclaration(kind="rfq_requirement", version="1"),
        artifact_version_ids=[UUID(rfq.arguments["artifact_id"])],
    )
    store = KernelStore(setup.engine)
    with store.transaction(rfq.scope) as (session, run):
        with pytest.raises(DomainError) as refused:
            ExtractionService(store, rfq.adapter, rfq.catalog)._bind(
                session, rfq.adapter.context(rfq.scope), rfq.scope, run, rfq_payload,
            )
    assert refused.value.detail["reason_key"] == "row_schema_not_project"


def test_a_candidate_the_person_could_not_confirm_goes_back_to_the_model(work):
    """The owner's own checks run before a candidate is kept (PI-04: a wrong task id)."""
    verify_test_target(work.setup.admin)
    f = intake_run(work)
    extracted(f)
    arguments = {
        "project_id": str(work.project_id),
        "wait": {"id": str(uuid4()), "revision": 1},
        "sources": [{"id": f.artifact, "revision": 1, "position": "line:1"}],
        "reason": "原文说对方已回复",
        "record": {"action": "reply", "status": "partial", "text": "Synthetic exact source",
                   "occurred_at": "2026-11-23T09:00:00+08:00",
                   "original_timezone": "Asia/Shanghai"},
    }
    source = model_for(f, OPERATION, arguments)
    bootstrap = Bootstrap(work.setup.engine)
    bootstrap.route = lambda *_: f.route
    key = execution_key(f.scope.run_id, source.model_call_id, 0)
    with pytest.raises(DomainError):
        bootstrap.prepare_candidate(f.scope, f.registry.get(OPERATION), deepcopy(arguments), key)
    with flow.scoped(work) as session:
        assert not [event for event in session.scalars(select(AgentEvent).where(
            AgentEvent.run_id == f.scope.run_id)) if event.body.get("kind") == intake.KIND]


def reply(work, f, wait, reason):
    """A model call that records a partial reply on an existing wait, cited by line 1."""
    arguments = {
        "project_id": str(work.project_id),
        "wait": wait,
        "sources": [{"id": f.artifact, "revision": 1, "position": "line:1"}],
        "reason": reason,
        "record": {"action": "reply", "status": "partial", "text": "Synthetic exact source",
                   "at": datetime.now(UTC).isoformat(), "original_timezone": "Asia/Shanghai"},
    }
    source = model_for(f, OPERATION, arguments)
    bootstrap = Bootstrap(work.setup.engine)
    bootstrap.route = lambda *_: f.route
    return bootstrap.prepare_candidate(f.scope, f.registry.get(OPERATION), arguments,
                                       execution_key(f.scope.run_id, source.model_call_id, 0))


def test_one_run_prepares_one_card_per_object_revision(work):
    """PF-01, 11-24: two cards for one revision, so confirming one made the other fail."""
    verify_test_target(work.setup.admin)
    f = intake_run(work)
    extracted(f)
    bootstrap, arguments, key = routed(work, f)
    created = bootstrap.prepare_candidate(f.scope, f.registry.get(OPERATION),
                                          deepcopy(arguments), key)
    assert flow.send(work, created["command"]).status_code == 200
    with flow.scoped(work) as session:
        version = session.scalar(select(ExternalWaitVersion).where(
            ExternalWaitVersion.project_id == work.project_id))
        current = session.scalar(select(ExternalWaitCurrent).where(
            ExternalWaitCurrent.wait_id == version.wait_id))
        wait = {"id": str(current.wait_id), "revision": current.revision}

    first = reply(work, f, wait, "原文说对方已部分回复")
    with pytest.raises(DomainError) as twice:
        reply(work, f, wait, "原文另一处也说对方回复了")
    assert twice.value.code == "DUPLICATE_INTENT_CONFLICT"
    assert twice.value.detail["reason_key"] == "intake_same_target"
    assert twice.value.detail["candidate_event_id"] == first["event_id"]
    with flow.scoped(work) as session:
        cards = [event for event in session.scalars(select(AgentEvent).where(
            AgentEvent.run_id == f.scope.run_id)) if event.body.get("kind") == intake.KIND]
    assert len(cards) == 2, "The created wait and the first reply; the second reply is not kept"

    # Once the first reply is confirmed the wait moves on, and its new revision may be routed.
    assert flow.send(work, first["command"]).status_code == 200
    later = reply(work, f, {**wait, "revision": wait["revision"] + 1}, "原文另一处也说对方回复了")
    assert later["state"] == "candidate"

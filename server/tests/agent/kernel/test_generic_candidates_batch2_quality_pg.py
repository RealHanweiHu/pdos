"""D712 batch 2 on real PostgreSQL: quality-issue triage becomes a durable generic candidate
that freezes the page's complete read set (no model calls).

The candidate is drafted for the named quality person who would triage on the page, previewed
and saved once by that person, and reads back as adopted with its own receipt.
"""

# ruff: noqa: F811 - imported fixtures deliberately register their dependencies

from copy import deepcopy

from projects.test_project_first_plan import accepted
from quality.execution.fixtures import (  # noqa: F401
    accepted_work,
    command,
    create_issue,
    issue_current,
    known_configuration,
    launch_work,
    operational_work,
    publish_policy,
    quality_work,
    ready_work,
    results_work,
)

from pdos_next.agent.domain_bindings import domain_candidates, generic_candidates
from pdos_next.agent.domain_bindings.bootstrap import Bootstrap
from pdos_next.agent.kernel.bindings import execution_key
from pdos_next.agent.session.models import AgentRun
from pdos_next.agent.session.run_store import KernelStore
from pdos_next.core.database import tenant_session
from pdos_next.core.safety import verify_test_target
from tests.agent.kernel.test_domain_adapter_transactions import fixture
from tests.agent.kernel.test_snapshot_proof_transactions import model_for


def _draft(caller, skill_key, groups, operation, arguments):
    """小Pai drafts ``operation`` in a run requested by ``caller`` (a named page person)."""
    f = fixture(caller, skill_key=skill_key, tool_groups=groups)
    f.store = KernelStore(caller.engine)
    source = model_for(f, operation, arguments)
    bootstrap = Bootstrap(caller.engine)
    bootstrap.route = lambda *_: f.route
    key = execution_key(f.scope.run_id, source.model_call_id, 0)
    prepared = bootstrap.prepare_candidate(
        f.scope, f.registry.get(operation), deepcopy(arguments), key
    )
    assert prepared["state"] == "candidate" and prepared["event_id"]
    return f, prepared


def _feed(caller, f):
    with tenant_session(
        caller.engine, caller.tenant, actor_id=caller.human, requester_id=caller.human,
        category_id=caller.category,
    ) as session:
        run = session.get(AgentRun, f.scope.run_id)
        return domain_candidates.read(session, caller.ctx, run)["items"]


def _reads(command):
    return {(str(r["artifact_id"]), r["expected_revision"]) for r in command["source_read_set"]}


def _confirmed(caller, f, prepared, operation):
    [item] = _feed(caller, f)
    assert item["kind"] == "generic" and item["state"] == "pending"
    assert item["summary"]["label"] == generic_candidates.OPERATION_LABELS[operation]
    receipt, _ = accepted(caller, prepared["command"])
    assert receipt["operation"] == operation
    [after] = _feed(caller, f)
    assert after["state"] == "adopted" and after["receipt"]["id"] == receipt["id"]
    return receipt


def test_quality_issue_triage_candidate_freezes_the_page_reads_and_saves_once(quality_work):
    work = quality_work
    verify_test_target(work.setup.admin)
    publish_policy(work)
    receipt, _ = create_issue(work)
    issue_id = receipt["result"]["issue_id"]
    arguments = {
        "issue_id": issue_id,
        "expected_issue_revision": 1,
        "reason": "按失效记录分拣：确认为本批次问题，待围堵",
    }
    f, prepared = _draft(work.quality, "quality_issue", (), "quality.issue.triage", arguments)
    page = command(work, "quality.issue.triage", arguments)
    assert _reads(prepared["command"]) == _reads(page) and page["source_read_set"]
    _confirmed(work.quality, f, prepared, "quality.issue.triage")
    assert issue_current(work, issue_id)["revision"] == 2
